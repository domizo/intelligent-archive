use crate::{Error, Result};
use cap_fs_ext::DirExt;
#[cfg(not(target_os = "macos"))]
use cap_std::ambient_authority;
use cap_std::fs::{Dir, Metadata};
use std::fs;
use std::io;
#[cfg(not(target_os = "macos"))]
use std::path::Component;
use std::path::{Path, PathBuf};

/// Paths used for local allowlists and sensitive sidecars may not traverse parents,
/// name alternate NTFS streams or select a remote/device namespace.
pub(crate) fn absolute_local_path(path: &Path) -> Result<PathBuf> {
    use std::path::Component;
    for part in path.components() {
        if part == Component::ParentDir {
            return Err(Error::Policy("parent traversal in local file path"));
        }
        #[cfg(windows)]
        if let Component::Normal(name) = part {
            // Includes colon, reserved device basenames and ambiguous trailing dots/spaces.
            aiarc_format::validate_path(
                name.to_str()
                    .ok_or(Error::Policy("invalid local file path"))?,
            )?;
        }
    }
    let absolute = std::path::absolute(path)?;
    #[cfg(windows)]
    if !matches!(absolute.components().next(), Some(Component::Prefix(p))
        if matches!(p.kind(), std::path::Prefix::Disk(_) | std::path::Prefix::VerbatimDisk(_)))
    {
        return Err(Error::Policy("expected a local disk path"));
    }
    Ok(absolute)
}

pub(crate) fn check_type(meta: &Metadata) -> Result<()> {
    #[cfg(windows)]
    {
        use cap_std::fs::MetadataExt;
        use windows_sys::Win32::Storage::FileSystem::FILE_ATTRIBUTE_REPARSE_POINT;
        if meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return Err(Error::Policy("reparse points are not supported"));
        }
    }
    if meta.is_dir() || meta.is_file() {
        Ok(())
    } else {
        Err(Error::Policy(
            "symlinks and special files are not supported",
        ))
    }
}

/// Open one regular entry inside a pinned directory, rejecting a symlink,
/// special file, or Windows reparse point at both inspection and open.
pub(crate) fn open_regular_nofollow(
    parent: &Dir,
    name: &std::ffi::OsStr,
    mut options: cap_std::fs::OpenOptions,
) -> Result<cap_std::fs::File> {
    use cap_fs_ext::{FollowSymlinks, OpenOptionsFollowExt};
    let named = parent.symlink_metadata(name)?;
    check_type(&named)?;
    if !named.is_file() {
        return Err(Error::Policy("expected a regular file"));
    }
    options.read(true).follow(FollowSymlinks::No);
    #[cfg(unix)]
    cap_fs_ext::OpenOptionsSyncExt::nonblock(&mut options, true);
    let file = parent.open_with(name, &options)?;
    let metadata = file.metadata()?;
    check_type(&metadata)?;
    if !metadata.is_file() {
        return Err(Error::Policy("expected a regular file"));
    }
    Ok(file)
}

fn child_dir(dir: &Dir, name: &std::ffi::OsStr) -> Result<Dir> {
    check_type(&dir.symlink_metadata(name)?)?;
    let child = dir.open_dir_nofollow(name)?;
    check_type(&child.dir_metadata()?)?;
    Ok(child)
}

/// Resolves existing directory arguments without following any links.
#[cfg(not(target_os = "macos"))]
pub(crate) fn physical_dir(path: &Path) -> Result<Dir> {
    let absolute = std::path::absolute(path)?;
    let mut parts = absolute.components().peekable();
    let mut anchor = PathBuf::new();
    while let Some(part @ (Component::Prefix(_) | Component::RootDir)) = parts.peek().copied() {
        anchor.push(part.as_os_str());
        parts.next();
    }
    let mut dir = Dir::open_ambient_dir(anchor, ambient_authority())?;
    for part in parts {
        match part {
            Component::Normal(name) => dir = child_dir(&dir, name)?,
            Component::ParentDir => dir = dir.open_parent_dir(ambient_authority())?,
            Component::CurDir => {}
            _ => return Err(Error::Policy("invalid filesystem path")),
        }
    }
    Ok(dir)
}

#[cfg(target_os = "macos")]
pub(crate) fn physical_dir(path: &Path) -> Result<Dir> {
    open_darwin_dir(path, rustix::fs::OFlags::RDONLY)
}

/// A selected member's parent needs lookup access to its name, not directory
/// enumeration. In particular, a Finder grant can cover only the member.
pub(crate) fn search_dir(path: &Path) -> Result<Dir> {
    #[cfg(target_os = "macos")]
    {
        open_darwin_dir(
            path,
            rustix::fs::OFlags::from_bits_retain(libc::O_SEARCH as u32),
        )
    }
    #[cfg(not(target_os = "macos"))]
    physical_dir(path)
}

#[cfg(target_os = "macos")]
fn open_darwin_dir(path: &Path, access: rustix::fs::OFlags) -> Result<Dir> {
    use rustix::fs::{Mode, OFlags, open};
    use rustix::io::Errno;

    // Let the kernel traverse intermediate directories without opening them
    // for reading. NOFOLLOW_ANY rejects links in every component atomically.
    let absolute = std::path::absolute(path)?;
    let directory = open(
        &absolute,
        access | OFlags::DIRECTORY | OFlags::NOFOLLOW_ANY | OFlags::CLOEXEC,
        Mode::empty(),
    );
    match directory {
        Ok(fd) => Ok(Dir::from_std_file(fs::File::from(fd))),
        Err(Errno::LOOP) => Err(Error::Policy(
            "symlinks and special files are not supported",
        )),
        Err(err) => Err(io::Error::from(err).into()),
    }
}

/// Archive paths have already passed portable-path and depth checks.
pub(crate) fn record_parent<'a>(root: &Dir, path: &'a str) -> Result<(Dir, &'a str)> {
    let mut dir = root.try_clone()?;
    let mut parts = path.split('/').peekable();
    while let Some(part) = parts.next() {
        if parts.peek().is_none() {
            return Ok((dir, part));
        }
        dir = child_dir(&dir, part.as_ref())?;
    }
    Err(Error::Policy("empty archive path"))
}

pub(crate) struct Output {
    pub(crate) parent: PathBuf,
    pub(crate) path: PathBuf,
}

impl Output {
    pub(crate) fn new(path: &Path) -> Result<Self> {
        let name = path
            .file_name()
            .ok_or(Error::Policy("output needs a new name"))?;
        let parent = path
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or(Path::new("."));
        physical_dir(parent)?;
        // Both the staging name and destination live in this trusted, existing parent.
        let parent = fs::canonicalize(parent)?;
        let path = parent.join(name);
        match fs::symlink_metadata(&path) {
            Ok(_) => Err(Error::Policy("output already exists")),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Self { parent, path }),
            Err(e) => Err(e.into()),
        }
    }

    pub(crate) fn sync_parent(&self) -> Result<()> {
        #[cfg(unix)]
        fs::File::open(&self.parent)?.sync_all().map_err(|e| {
            io::Error::new(
                e.kind(),
                format!("output published, parent directory sync failed: {e}"),
            )
        })?;
        Ok(())
    }
}

pub(crate) fn publication_error(error: io::Error) -> Error {
    if error.kind() == io::ErrorKind::AlreadyExists {
        Error::Policy("output already exists")
    } else {
        Error::Io(error)
    }
}

#[cfg(feature = "protection")]
pub(crate) fn stage_file(
    target: &Output,
    write: impl FnOnce(&mut fs::File) -> Result<()>,
) -> Result<()> {
    let mut staging = tempfile::Builder::new()
        .prefix(".aiarc-protection-")
        .tempfile_in(&target.parent)?;
    write(staging.as_file_mut())?;
    staging.as_file().sync_all()?;
    staging
        .persist_noclobber(&target.path)
        .map_err(|error| publication_error(error.error))?;
    target.sync_parent()
}

pub(crate) fn publish_directory(staging: &Path, target: &Output) -> Result<()> {
    #[cfg(any(target_os = "macos", target_os = "linux"))]
    {
        use rustix::fs::{CWD, RenameFlags, renameat_with};
        renameat_with(CWD, staging, CWD, &target.path, RenameFlags::NOREPLACE)
            .map_err(|e| publication_error(e.into()))?;
    }
    #[cfg(windows)]
    {
        use std::os::windows::ffi::OsStrExt;
        use windows_sys::Win32::Storage::FileSystem::{MOVEFILE_WRITE_THROUGH, MoveFileExW};
        let src: Vec<_> = staging.as_os_str().encode_wide().chain(Some(0)).collect();
        let dst: Vec<_> = target
            .path
            .as_os_str()
            .encode_wide()
            .chain(Some(0))
            .collect();
        // SAFETY: buffers remain live and NUL-terminated for the synchronous call.
        // No REPLACE_EXISTING or COPY_ALLOWED flag is passed.
        if unsafe { MoveFileExW(src.as_ptr(), dst.as_ptr(), MOVEFILE_WRITE_THROUGH) } == 0 {
            return Err(publication_error(io::Error::last_os_error()));
        }
    }
    #[cfg(not(any(target_os = "macos", target_os = "linux", windows)))]
    return Err(Error::Unsupported(
        "exclusive directory publication unavailable",
    ));
    target.sync_parent()
}
