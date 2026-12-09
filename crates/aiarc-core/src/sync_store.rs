//! Filesystem storage for immutable sync objects and their mutable HEAD.

use crate::fsutil::{Output, check_type, physical_dir, publish_directory};
use crate::{Error, Result};
use blake3::Hash;
use cap_fs_ext::{DirExt, FollowSymlinks, MetadataExt, OpenOptionsFollowExt};
use cap_std::ambient_authority;
use cap_std::fs::{Dir, File, OpenOptions};
use std::collections::HashMap;
use std::ffi::OsString;
use std::io::{self, Read, Write};
use std::path::Path;

const OBJECTS: &str = "objects";
const HEAD: &str = "HEAD";
const LOCK: &str = "LOCK";
const HEAD_BYTES: usize = 65;
const MAX_INVENTORY_ENTRIES: usize = 262_144;

pub(crate) struct LocalStore {
    root: Dir,
    objects: Dir,
}

impl LocalStore {
    pub(crate) fn init(path: &Path) -> Result<()> {
        Self::stage(&Output::new(path)?, |_| Ok(()))
    }

    /// Build a store in a private directory and publish it under a new name.
    pub(crate) fn stage<T>(target: &Output, build: impl FnOnce(&Self) -> Result<T>) -> Result<T> {
        let stage = tempfile::Builder::new()
            .prefix(".aiarc-sync-store-")
            .tempdir_in(&target.parent)?;
        let result = {
            let root = physical_dir(stage.path())?;
            root.create_dir(OBJECTS)?;
            root.open_with(LOCK, OpenOptions::new().write(true).create_new(true))?
                .sync_all()?;
            let objects = open_objects(&root)?;
            let store = Self { root, objects };
            let result = build(&store)?;
            sync_directory(&store.objects)?;
            sync_directory(&store.root)?;
            result
        };
        publish_directory(stage.path(), target)?;
        Ok(result)
    }

    pub(crate) fn open(path: &Path) -> Result<Self> {
        let root = physical_dir(path)?;
        let objects = open_objects(&root)?;
        lock_identity(&open_regular(&root, LOCK, false)?)?;
        Ok(Self { root, objects })
    }

    /// Compare directory identities so case aliases cannot hide a nested output.
    pub(crate) fn ensure_output_outside(&self, target: &Output) -> Result<()> {
        let source_id = directory_identity(&self.root)?;
        let source_objects_id = directory_identity(&self.objects)?;
        let mut directory = physical_dir(&target.parent)?;
        let mut ancestors = target.parent.ancestors().peekable();
        while ancestors.next().is_some() {
            let identity = directory_identity(&directory)?;
            if identity == source_id || identity == source_objects_id {
                return Err(Error::Policy("sync output is inside the source store"));
            }
            if ancestors.peek().is_some() {
                directory = directory.open_parent_dir(ambient_authority())?;
            }
        }
        Ok(())
    }

    /// Inventory unreferenced files without opening their contents or following links.
    pub(crate) fn omitted(&self, reachable: &HashMap<Hash, usize>) -> Result<(usize, u64, usize)> {
        let (mut objects, mut bytes, mut ignored) = (0, 0_u64, 0);
        for (index, entry) in self.objects.entries()?.enumerate() {
            if index >= MAX_INVENTORY_ENTRIES {
                return Err(Error::Limit("sync store inventory entry count"));
            }
            let name = entry?.file_name();
            let digest = name.to_str().and_then(|text| {
                let digest = Hash::from_hex(text).ok()?;
                (text == digest.to_hex().as_str()).then_some(digest)
            });
            let Some(digest) = digest else {
                ignored += 1;
                continue;
            };
            if reachable.contains_key(&digest) {
                continue;
            }
            let metadata = match self.objects.symlink_metadata(&name) {
                Ok(metadata) => metadata,
                Err(error) if error.kind() == io::ErrorKind::NotFound => continue,
                Err(error) => return Err(error.into()),
            };
            if !metadata.is_file() || check_type(&metadata).is_err() {
                ignored += 1;
                continue;
            }
            objects += 1;
            bytes = bytes
                .checked_add(metadata.len())
                .ok_or(Error::Limit("sync omitted object bytes"))?;
        }
        Ok((objects, bytes, ignored))
    }

    pub(crate) fn head(&self) -> Result<Option<Hash>> {
        let bytes = match read_bounded(&self.root, HEAD, HEAD_BYTES) {
            Ok(bytes) => bytes,
            Err(Error::Io(error)) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
            Err(error) => return Err(error),
        };
        let hex = bytes
            .strip_suffix(b"\n")
            .ok_or(Error::Invalid("invalid sync HEAD"))?;
        let digest = Hash::from_hex(hex).map_err(|_| Error::Invalid("invalid sync HEAD"))?;
        if hex != digest.to_hex().as_bytes() {
            return Err(Error::Invalid("noncanonical sync HEAD"));
        }
        Ok(Some(digest))
    }

    pub(crate) fn get(&self, digest: Hash, max_bytes: usize) -> Result<Vec<u8>> {
        let bytes = read_bounded(&self.objects, digest.to_hex().as_str(), max_bytes)?;
        if blake3::hash(&bytes) != digest {
            return Err(Error::Invalid("sync object checksum mismatch"));
        }
        Ok(bytes)
    }

    pub(crate) fn put(&self, bytes: &[u8]) -> Result<(Hash, bool)> {
        let digest = blake3::hash(bytes);
        let check_existing = |existing: Vec<u8>| {
            if existing == bytes {
                Ok((digest, false))
            } else {
                Err(Error::Invalid(
                    "sync object content conflicts with its digest",
                ))
            }
        };
        match self.get(digest, bytes.len()) {
            Ok(existing) => return check_existing(existing),
            Err(Error::Io(error)) if error.kind() == io::ErrorKind::NotFound => {}
            Err(error) => return Err(error),
        }

        let stage = Stage::synced(&self.objects, bytes)?;
        match self
            .objects
            .hard_link(&stage.name, &self.objects, digest.to_hex().as_str())
        {
            Ok(()) => Ok((digest, true)),
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {
                check_existing(self.get(digest, bytes.len())?)
            }
            Err(e) => Err(e.into()),
        }
    }

    pub(crate) fn compare_and_swap_head(&self, expected: Option<Hash>, new: Hash) -> Result<()> {
        let lock = open_regular(&self.root, LOCK, true)?;
        let identity = lock_identity(&lock)?;
        let lock = lock.into_std();
        lock.lock()?;
        if self.head()? != expected {
            return Err(Error::Policy("sync HEAD changed during upload"));
        }

        // Newly linked objects must be durable before a HEAD can reference them.
        open_regular(&self.objects, new.to_hex().as_str(), false)?;
        sync_directory(&self.objects)?;
        let mut bytes = [b'\n'; HEAD_BYTES];
        bytes[..HEAD_BYTES - 1].copy_from_slice(new.to_hex().as_bytes());
        let stage = Stage::synced(&self.root, &bytes)?;
        if lock_identity(&open_regular(&self.root, LOCK, false)?)? != identity {
            return Err(Error::Policy("sync lock changed during upload"));
        }
        if directory_identity(&self.objects)? != directory_identity(&open_objects(&self.root)?)? {
            return Err(Error::Policy(
                "sync objects directory changed during upload",
            ));
        }
        self.root.rename(&stage.name, &self.root, HEAD)?;
        sync_directory(&self.root).map_err(|error| {
            io::Error::new(
                error.kind(),
                format!("sync HEAD published, directory sync failed: {error}"),
            )
            .into()
        })
    }
}

fn directory_identity(directory: &Dir) -> Result<(u64, u64)> {
    let metadata = directory.dir_metadata()?;
    Ok((metadata.dev(), metadata.ino()))
}

fn open_objects(root: &Dir) -> Result<Dir> {
    check_type(&root.symlink_metadata(OBJECTS)?)?;
    let objects = root.open_dir_nofollow(OBJECTS)?;
    check_type(&objects.dir_metadata()?)?;
    Ok(objects)
}

fn open_regular(directory: &Dir, name: &str, writable: bool) -> Result<File> {
    let named = directory.symlink_metadata(name)?;
    check_type(&named)?;
    if !named.is_file() {
        return Err(Error::Policy("sync store requires a regular file"));
    }
    let mut options = OpenOptions::new();
    options
        .read(true)
        .write(writable)
        .follow(FollowSymlinks::No);
    #[cfg(unix)]
    cap_fs_ext::OpenOptionsSyncExt::nonblock(&mut options, true);
    let file = directory.open_with(name, &options)?;
    let metadata = file.metadata()?;
    check_type(&metadata)?;
    if !metadata.is_file() {
        return Err(Error::Policy("sync store requires a regular file"));
    }
    Ok(file)
}

fn lock_identity(file: &File) -> Result<(u64, u64)> {
    let metadata = file.metadata()?;
    if metadata.nlink() != 1 || metadata.len() != 0 {
        return Err(Error::Policy("invalid sync lock file"));
    }
    Ok((metadata.dev(), metadata.ino()))
}

fn read_bounded(directory: &Dir, name: &str, max_bytes: usize) -> Result<Vec<u8>> {
    let mut file = open_regular(directory, name, false)?;
    let length = usize::try_from(file.metadata()?.len())
        .map_err(|_| Error::Limit("sync store object size"))?;
    if length > max_bytes {
        return Err(Error::Limit("sync store object size"));
    }
    let mut bytes = vec![0; length];
    file.read_exact(&mut bytes)?;
    if file.read(&mut [0])? != 0 {
        return Err(Error::Invalid("sync store object grew during read"));
    }
    Ok(bytes)
}

struct Stage<'a> {
    directory: &'a Dir,
    name: OsString,
}

impl<'a> Stage<'a> {
    fn synced(directory: &'a Dir, bytes: &[u8]) -> Result<Self> {
        // tempfile selects collision-resistant names. Creation and cleanup stay relative to
        // the open directory handle.
        let temp = tempfile::Builder::new()
            .prefix(".aiarc-sync-")
            .disable_cleanup(true)
            .make_in(".", |path| {
                let mut options = OpenOptions::new();
                options
                    .write(true)
                    .create_new(true)
                    .follow(FollowSymlinks::No);
                #[cfg(unix)]
                {
                    use cap_std::fs::OpenOptionsExt;
                    options.mode(0o600);
                }
                directory.open_with(path.file_name().expect("generated filename"), &options)
            })?;
        let stage = Self {
            directory,
            name: temp.path().file_name().expect("generated filename").into(),
        };
        let mut file = temp.into_file();
        file.write_all(bytes)?;
        file.sync_all()?;
        Ok(stage)
    }
}

impl Drop for Stage<'_> {
    fn drop(&mut self) {
        let _ = self.directory.remove_file(&self.name);
    }
}

#[cfg(unix)]
fn sync_directory(directory: &Dir) -> io::Result<()> {
    directory.open(".")?.sync_all()
}

#[cfg(windows)]
fn sync_directory(_directory: &Dir) -> io::Result<()> {
    // File contents are flushed before publication. Directory fsync is unavailable here.
    Ok(())
}
