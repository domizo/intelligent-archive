use crate::codec::{ZstdDictionary, decode_chunk, decode_chunk_with_dictionary};
use crate::fsutil::{
    Output, check_type, physical_dir, publication_error, record_parent, search_dir,
};
use crate::preview::PreviewBuilder;
use crate::{ArchiveReader, Error, LocalFile, Result};
use aiarc_format::{
    CODEC_ZSTD_DICTIONARY, ChunkRecord, FileRecord, MAX_ARCHIVE, MAX_CHUNKS, MAX_DICTIONARY_CHUNK,
    MAX_FILES, MAX_LOGICAL, MAX_METADATA, MAX_REFS, Metadata, Section, ZSTD_DICTIONARY,
    collision_key, encode_dictionary_header, encode_directory, encode_footer, encode_header,
    encode_metadata, validate_path,
};
use cap_fs_ext::{DirExt, FollowSymlinks, OpenOptionsFollowExt};
use cap_std::fs::{Dir, Metadata as FsMetadata, OpenOptions};
use fastcdc::v2020::StreamCDC;
use filetime::FileTime;
use lru::LruCache;
use std::collections::{HashMap, HashSet};
use std::fs::File;
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::num::NonZeroUsize;
use std::path::{Path, PathBuf};
use std::rc::Rc;

const KIB: u32 = 1024;
const MEMORY_BUDGET: usize = 512 * 1024 * 1024;
pub const MAX_PACK_SELECTION: usize = 256;

#[derive(Debug, Clone)]
pub struct PackOptions {
    pub compression_level: i32,
}

impl Default for PackOptions {
    fn default() -> Self {
        Self {
            compression_level: 3,
        }
    }
}

#[derive(PartialEq, Eq, Debug)]
struct Stamp {
    dir: bool,
    size: u64,
    mtime: Option<FileTime>,
    mode: Option<u16>,
    #[cfg(unix)]
    identity: (u64, u64, i64, i64),
    #[cfg(windows)]
    created: u64,
}

impl Stamp {
    fn read(meta: &FsMetadata) -> Result<Self> {
        use cap_std::fs::MetadataExt;
        check_type(meta)?;
        #[cfg(unix)]
        let mode = Some((meta.mode() & 0o777) as u16);
        #[cfg(not(unix))]
        let mode = None;
        Ok(Self {
            dir: meta.is_dir(),
            size: if meta.is_dir() { 0 } else { meta.len() },
            mtime: meta
                .modified()
                .ok()
                .map(|t| FileTime::from_system_time(t.into_std())),
            mode,
            #[cfg(unix)]
            identity: (meta.dev(), meta.ino(), meta.ctime(), meta.ctime_nsec()),
            #[cfg(windows)]
            created: meta.creation_time(),
        })
    }

    fn check(&self, meta: &FsMetadata) -> Result<()> {
        if *self != Self::read(meta)? {
            return Err(Error::Policy("input changed while packing"));
        }
        Ok(())
    }
}

// Charge conservative allowances for vector spare capacity, hash tables, and
// the simultaneous inventory + output records. Encoded bytes are checked separately.
fn charge(remaining: &mut usize, amount: usize) -> Result<()> {
    *remaining = remaining
        .checked_sub(amount)
        .ok_or(Error::Limit("writer metadata memory"))?;
    Ok(())
}

#[derive(Default)]
struct Inventory {
    entries: Vec<(String, usize, Stamp)>,
    logical_bytes: u64,
}

impl Inventory {
    fn add(&mut self, path: String, root: usize, stamp: Stamp, budget: &mut usize) -> Result<()> {
        if self.entries.len() >= MAX_FILES {
            return Err(Error::Limit("input entry count"));
        }
        validate_path(&path)?;
        charge(budget, 768 + path.len() * 8)?;
        self.logical_bytes = self
            .logical_bytes
            .checked_add(stamp.size)
            .filter(|v| *v <= MAX_LOGICAL)
            .ok_or(Error::Limit("logical input size"))?;
        self.entries.push((path, root, stamp));
        Ok(())
    }

    fn scan(
        &mut self,
        dir: &Dir,
        root: usize,
        parent: &str,
        budget: &mut usize,
        progress: &dyn Fn(u64, u64) -> Result<()>,
    ) -> Result<()> {
        let initial = Stamp::read(&dir.dir_metadata()?)?;
        for entry in dir.entries()? {
            progress(0, 0)?;
            let name = entry?.file_name();
            let name = name.to_str().ok_or(Error::Policy("non-UTF-8 name"))?;
            let path = if parent.is_empty() {
                name.to_owned()
            } else {
                format!("{parent}/{name}")
            };
            let meta = dir.symlink_metadata(name)?;
            let stamp = Stamp::read(&meta)?;
            let is_dir = stamp.dir;
            if is_dir {
                self.add(path.clone(), root, stamp, budget)?;
                self.scan(&dir.open_dir_nofollow(name)?, root, &path, budget, progress)?;
            } else {
                self.add(path, root, stamp, budget)?;
            }
        }
        initial.check(&dir.dir_metadata()?)
    }
}

struct InputRoot {
    directory: Rc<Dir>,
    member: Option<(String, Stamp)>,
}

impl InputRoot {
    fn contents(directory: Dir) -> Self {
        Self {
            directory: Rc::new(directory),
            member: None,
        }
    }

    fn member(directory: Rc<Dir>, name: &str) -> Result<Self> {
        validate_path(name)?;
        let stamp = Stamp::read(&directory.symlink_metadata(name)?)?;
        Ok(Self {
            directory,
            member: Some((name.to_owned(), stamp)),
        })
    }

    fn check_output(&self, target: &Output) -> Result<()> {
        let selected;
        let directory = match &self.member {
            None => &*self.directory,
            Some((name, stamp)) if stamp.dir => {
                selected = self.directory.open_dir_nofollow(name)?;
                stamp.check(&selected.dir_metadata()?)?;
                &selected
            }
            Some(_) => return Ok(()),
        };
        if directory_contains(directory, &target.parent)? {
            return Err(Error::Policy("output is inside input tree"));
        }
        Ok(())
    }
}

#[cfg(target_os = "macos")]
fn directory_contains(directory: &Dir, path: &Path) -> Result<bool> {
    use cap_std::fs::MetadataExt as _;
    use std::os::unix::fs::MetadataExt as _;

    // Authorization to write in the output directory does not authorize
    // opening its ancestors for directory reads. Their identities are metadata.
    let source = directory.dir_metadata()?;
    for ancestor in path.ancestors() {
        let candidate = std::fs::symlink_metadata(ancestor)?;
        if !candidate.is_dir() {
            return Err(Error::Policy("output parent changed type"));
        }
        if (candidate.dev(), candidate.ino()) == (source.dev(), source.ino()) {
            return Ok(true);
        }
    }
    Ok(false)
}

#[cfg(not(target_os = "macos"))]
fn directory_contains(directory: &Dir, path: &Path) -> Result<bool> {
    let identity = same_file::Handle::from_file(directory.try_clone()?.into_std_file())?;
    for ancestor in path.ancestors() {
        if same_file::Handle::from_path(ancestor)? == identity {
            return Ok(true);
        }
    }
    Ok(false)
}

struct DictionaryCompression<'a> {
    bytes: &'a [u8],
    decoder: ZstdDictionary,
    compressor: zstd::bulk::Compressor<'static>,
    used: bool,
}

impl<'a> DictionaryCompression<'a> {
    fn new(bytes: &'a [u8], level: i32) -> Result<Self> {
        let decoder = ZstdDictionary::new(bytes)?;
        let compressor = zstd::bulk::Compressor::with_dictionary(level, bytes)?;
        Ok(Self {
            bytes,
            decoder,
            compressor,
            used: false,
        })
    }
}

struct DataWriter<'a, 'dictionary> {
    output: &'a mut File,
    preview: Option<PreviewBuilder>,
    completed: u64,
    total: u64,
    progress: &'a dyn Fn(u64, u64) -> Result<()>,
    compressor: zstd::bulk::Compressor<'static>,
    dictionary: Option<DictionaryCompression<'dictionary>>,
    chunks: Vec<ChunkRecord>,
    known: HashMap<([u8; 32], u32), usize>,
    recent: LruCache<usize, Vec<u8>>,
    end: u64,
    references: usize,
    budget: usize,
}

impl DataWriter<'_, '_> {
    fn store(&mut self, raw: Vec<u8>) -> Result<u64> {
        if self.references == MAX_REFS {
            return Err(Error::Limit("total chunk references"));
        }
        self.references += 1;
        charge(&mut self.budget, 16)?;
        let len = u32::try_from(raw.len()).map_err(|_| Error::Limit("chunk size"))?;
        let digest = *blake3::hash(&raw).as_bytes();
        if let Some(&index) = self.known.get(&(digest, len)) {
            let entry = &self.chunks[index];
            if !self.recent.contains(&index) {
                let mut stored = vec![0; entry.stored_len as usize];
                self.output.seek(SeekFrom::Start(entry.stored_offset))?;
                self.output.read_exact(&mut stored)?;
                self.output.seek(SeekFrom::Start(self.end))?;
                let decoded = if entry.codec_id == CODEC_ZSTD_DICTIONARY {
                    let dictionary = self
                        .dictionary
                        .as_ref()
                        .ok_or(Error::Invalid("staged dictionary is missing"))?;
                    decode_chunk_with_dictionary(&stored, entry, &dictionary.decoder)?
                } else {
                    decode_chunk(&stored, entry)?
                };
                self.recent.put(index, decoded);
            }
            if self.recent.get(&index) != Some(&raw) {
                return Err(Error::Invalid(
                    "chunk digest collision or staging corruption",
                ));
            }
            return Ok(entry.id);
        }
        if self.chunks.len() >= MAX_CHUNKS {
            return Err(Error::Limit("unique chunks"));
        }
        charge(&mut self.budget, 384)?;
        let compressed = self.compressor.compress(&raw)?;
        let (mut codec_id, mut stored) = if compressed.len() < raw.len() {
            (1, compressed.as_slice())
        } else {
            (0, raw.as_slice())
        };
        let dictionary_frame;
        if len <= MAX_DICTIONARY_CHUNK
            && let Some(dictionary) = &mut self.dictionary
        {
            dictionary_frame = dictionary.compressor.compress(&raw)?;
            if dictionary_frame.len() < stored.len() {
                codec_id = CODEC_ZSTD_DICTIONARY;
                stored = &dictionary_frame;
                dictionary.used = true;
            }
        }
        let offset = self.end;
        self.end = self
            .end
            .checked_add(stored.len() as u64)
            .filter(|v| *v <= MAX_ARCHIVE)
            .ok_or(Error::Limit("archive size"))?;
        self.output.write_all(stored)?;
        let index = self.chunks.len();
        let id = index as u64 + 1;
        self.chunks.push(ChunkRecord {
            id,
            digest,
            raw_len: len,
            stored_offset: offset,
            stored_len: stored.len() as u32,
            codec_id,
        });
        self.known.insert((digest, len), index);
        self.recent.put(index, raw);
        Ok(id)
    }

    fn read_entry(
        &mut self,
        root: &Dir,
        path: String,
        stamp: Stamp,
        id: u64,
    ) -> Result<FileRecord> {
        let (parent, name) = record_parent(root, &path)?;
        stamp.check(&parent.symlink_metadata(name)?)?;
        let mut chunk_ids = Vec::new();
        let mut content_digest = None;
        let capture = self
            .preview
            .as_ref()
            .map_or(0, |p| p.input_limit(&path, stamp.size));
        let mut prefix = Vec::new();
        if !stamp.dir {
            let mut opts = OpenOptions::new();
            opts.read(true).follow(FollowSymlinks::No);
            #[cfg(unix)]
            cap_fs_ext::OpenOptionsSyncExt::nonblock(&mut opts, true);
            let mut file = parent.open_with(name, &opts)?;
            stamp.check(&file.metadata()?)?;
            let mut hasher = blake3::Hasher::new();
            let mut seen = 0u64;
            // StreamCDC fills its max-size window independently of OS read boundaries.
            for chunk in StreamCDC::new(&mut file, 16 * KIB, 64 * KIB, 256 * KIB) {
                let chunk = chunk.map_err(io::Error::from)?;
                seen = seen
                    .checked_add(chunk.data.len() as u64)
                    .filter(|v| *v <= stamp.size)
                    .ok_or(Error::Policy("input grew while packing"))?;
                if prefix.len() < capture {
                    prefix.extend_from_slice(
                        &chunk.data[..chunk.data.len().min(capture - prefix.len())],
                    );
                }
                self.completed += chunk.data.len() as u64;
                (self.progress)(self.completed, self.total)?;
                hasher.update(&chunk.data);
                chunk_ids.push(self.store(chunk.data)?);
            }
            if seen != stamp.size {
                return Err(Error::Policy("input size changed while packing"));
            }
            stamp.check(&file.metadata()?)?;
            stamp.check(&parent.symlink_metadata(name)?)?;
            content_digest = Some(*hasher.finalize().as_bytes());
        }
        let record = FileRecord {
            id,
            path,
            kind: u8::from(stamp.dir),
            size: stamp.size,
            mode: stamp.mode,
            mtime_sec: stamp.mtime.map(|t| t.unix_seconds()),
            mtime_nsec: stamp.mtime.map(|t| t.nanoseconds()),
            content_digest,
            chunk_ids,
        };
        if let Some(preview) = &mut self.preview {
            preview.add(&record, &prefix);
        }
        Ok(record)
    }
}

fn write_archive(
    file: &mut File,
    roots: Vec<InputRoot>,
    level: i32,
    preview: bool,
    progress: &dyn Fn(u64, u64) -> Result<()>,
    dictionary: Option<DictionaryCompression<'_>>,
) -> Result<u64> {
    let mut budget = MEMORY_BUDGET;
    let mut input = Inventory::default();
    let mut directories = Vec::with_capacity(roots.len());
    for (index, root) in roots.into_iter().enumerate() {
        progress(0, 0)?;
        if let Some((name, stamp)) = root.member {
            if stamp.dir {
                let child = root.directory.open_dir_nofollow(&name)?;
                stamp.check(&child.dir_metadata()?)?;
                input.add(name.clone(), index, stamp, &mut budget)?;
                input.scan(&child, index, &name, &mut budget, progress)?;
            } else {
                input.add(name, index, stamp, &mut budget)?;
            }
        } else {
            input.scan(&root.directory, index, "", &mut budget, progress)?;
        }
        directories.push(root.directory);
    }
    let total = input.logical_bytes;
    progress(0, total)?;
    input.entries.sort_unstable_by(|a, b| a.0.cmp(&b.0));
    {
        let mut keys = HashSet::new();
        for (path, _, _) in &input.entries {
            if !keys.insert(collision_key(path)) {
                return Err(Error::Policy("portable path collision"));
            }
        }
    }
    let header = encode_header();
    file.write_all(&header)?;
    let mut writer = DataWriter {
        output: file,
        completed: 0,
        total,
        progress,
        preview: preview.then(PreviewBuilder::default),
        end: header.len() as u64,
        compressor: zstd::bulk::Compressor::new(level)?,
        dictionary,
        chunks: Vec::new(),
        known: HashMap::new(),
        recent: LruCache::new(NonZeroUsize::new(16).unwrap()),
        references: 0,
        budget,
    };
    let mut files = Vec::with_capacity(input.entries.len());
    for (i, (path, root, stamp)) in input.entries.into_iter().enumerate() {
        (writer.progress)(writer.completed, total)?;
        files.push(writer.read_entry(&directories[root], path, stamp, i as u64 + 1)?);
    }
    let data_end = writer.end;
    let previews = writer.preview.take();
    let chunks = std::mem::take(&mut writer.chunks);
    let used_dictionary = writer
        .dictionary
        .take()
        .and_then(|dictionary| dictionary.used.then_some(dictionary.bytes));
    drop(writer);
    if used_dictionary.is_some() {
        file.seek(SeekFrom::Start(0))?;
        file.write_all(&encode_dictionary_header())?;
        file.seek(SeekFrom::Start(data_end))?;
    }
    let metadata = encode_metadata(&Metadata { files, chunks })?;
    if metadata.len() as u64 > MAX_METADATA {
        return Err(Error::Limit("encoded metadata size"));
    }
    let meta_len = metadata.len() as u64;
    let mut dir_offset = data_end
        .checked_add(meta_len)
        .ok_or(Error::Limit("archive size"))?;
    let mut sections = vec![
        Section {
            type_id: 1,
            flags: 3,
            offset: header.len() as u64,
            length: data_end - header.len() as u64,
            stored_digest: [0; 32],
        },
        Section {
            type_id: 2,
            flags: 1,
            offset: data_end,
            length: meta_len,
            stored_digest: *blake3::hash(&metadata).as_bytes(),
        },
    ];
    file.write_all(&metadata)?;
    if let Some(bytes) = used_dictionary {
        sections.push(Section {
            type_id: ZSTD_DICTIONARY,
            flags: 1,
            offset: dir_offset,
            length: bytes.len() as u64,
            stored_digest: *blake3::hash(bytes).as_bytes(),
        });
        dir_offset = dir_offset
            .checked_add(bytes.len() as u64)
            .ok_or(Error::Limit("archive length"))?;
        file.write_all(bytes)?;
    }
    if let Some(builder) = previews {
        let index = aiarc_format::encode_preview_index(&builder.entries);
        for (id, bytes) in [
            (aiarc_format::PREVIEW_INDEX, index),
            (aiarc_format::PREVIEW_PAYLOAD, builder.payload),
        ] {
            if bytes.is_empty() {
                continue;
            }
            sections.push(Section {
                type_id: id,
                flags: 0,
                offset: dir_offset,
                length: bytes.len() as u64,
                stored_digest: *blake3::hash(&bytes).as_bytes(),
            });
            dir_offset = dir_offset
                .checked_add(bytes.len() as u64)
                .ok_or(Error::Limit("archive length"))?;
            file.write_all(&bytes)?;
        }
    }
    let directory = encode_directory(&sections)?;
    let footer = encode_footer(dir_offset, &directory)?;
    dir_offset
        .checked_add((directory.len() + footer.len()) as u64)
        .filter(|v| *v <= MAX_ARCHIVE)
        .ok_or(Error::Limit("archive size"))?;
    file.write_all(&directory)?;
    file.write_all(&footer)?;
    Ok(total)
}

/// Stage and validate the whole file before attempting exclusive publication.
pub(crate) fn stage_archive(
    target: &Output,
    write: impl FnOnce(&mut File) -> Result<u64>,
    before_publish: impl FnOnce(&ArchiveReader<LocalFile>, u64) -> Result<()>,
) -> Result<()> {
    let mut staging = tempfile::Builder::new()
        .prefix(".aiarc-pack-")
        .tempfile_in(&target.parent)?;
    let total = write(staging.as_file_mut())?;
    staging.flush()?;
    staging.as_file().sync_all()?;
    let reader = ArchiveReader::open(LocalFile::open(staging.path())?)?;
    before_publish(&reader, total)?;
    drop(reader);
    staging
        .persist_noclobber(&target.path)
        .map_err(|e| publication_error(e.error))?;
    target.sync_parent()
}

pub fn pack_directory(input: &Path, output: &Path, options: &PackOptions) -> Result<()> {
    pack_roots(
        vec![InputRoot::contents(physical_dir(input)?)],
        output,
        options,
        false,
        &|_, _| Ok(()),
        None,
    )
}

/// Pack a directory with an optional codec for small chunks. The caller supplies a
/// trained Zstandard dictionary. It is embedded only when a chunk uses it.
pub fn pack_directory_with_dictionary(
    input: &Path,
    output: &Path,
    options: &PackOptions,
    dictionary: &[u8],
) -> Result<()> {
    pack_roots(
        vec![InputRoot::contents(physical_dir(input)?)],
        output,
        options,
        false,
        &|_, _| Ok(()),
        Some(dictionary),
    )
}

/// Pack a directory or one ordinary file, optionally creating a Preview index. A
/// callback error cancels staging, including after validation and before publication.
pub fn pack_with_progress(
    input: &Path,
    output: &Path,
    options: &PackOptions,
    preview: bool,
    progress: &(impl Fn(u64, u64) -> Result<()> + Sync),
) -> Result<()> {
    progress(0, 0)?;
    let root = if std::fs::symlink_metadata(input)?.is_file() {
        let (parent, name) = selection_path(input)?;
        let root = InputRoot::member(Rc::new(search_dir(parent)?), name)?;
        if root.member.as_ref().is_some_and(|(_, stamp)| stamp.dir) {
            return Err(Error::Policy("single input changed type"));
        }
        root
    } else {
        InputRoot::contents(physical_dir(input)?)
    };
    pack_roots(vec![root], output, options, preview, progress, None)
}

fn selection_path(input: &Path) -> Result<(&Path, &str)> {
    let parent = input
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let name = input
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or(Error::Policy("invalid input file name"))?;
    Ok((parent, name))
}

/// Pack selected files and folders under their own names without staging copies.
/// A one-item selection uses the existing file or directory behavior. Multiple
/// items must have distinct portable names and may not contain one another.
pub fn pack_selection_with_progress(
    inputs: &[impl AsRef<Path>],
    output: &Path,
    options: &PackOptions,
    preview: bool,
    progress: &(impl Fn(u64, u64) -> Result<()> + Sync),
) -> Result<()> {
    if let [input] = inputs {
        return pack_with_progress(input.as_ref(), output, options, preview, progress);
    }
    if inputs.is_empty() || inputs.len() > MAX_PACK_SELECTION {
        return Err(Error::Limit("pack selection count"));
    }
    let mut directories = HashMap::<PathBuf, (Rc<Dir>, PathBuf)>::new();
    let mut roots = Vec::with_capacity(inputs.len());
    let mut paths = Vec::with_capacity(inputs.len());
    let mut names = HashSet::new();
    for input in inputs {
        progress(0, 0)?;
        let (parent, name) = selection_path(input.as_ref())?;
        let parent = std::path::absolute(parent)?;
        let (directory, canonical) = match directories.entry(parent) {
            std::collections::hash_map::Entry::Occupied(entry) => entry.into_mut(),
            std::collections::hash_map::Entry::Vacant(entry) => {
                let directory = search_dir(entry.key())?;
                let canonical = std::fs::canonicalize(entry.key())?;
                entry.insert((Rc::new(directory), canonical))
            }
        };
        let root = InputRoot::member(Rc::clone(directory), name)?;
        let is_directory = root.member.as_ref().is_some_and(|(_, stamp)| stamp.dir);
        if !names.insert(collision_key(name)) {
            return Err(Error::Policy("portable path collision"));
        }
        paths.push((canonical.join(name), is_directory));
        roots.push(root);
    }
    for (index, (path, is_directory)) in paths.iter().enumerate() {
        if *is_directory
            && paths
                .iter()
                .enumerate()
                .any(|(other, (candidate, _))| other != index && candidate.starts_with(path))
        {
            return Err(Error::Policy("selected input trees overlap"));
        }
    }
    pack_roots(roots, output, options, preview, progress, None)
}

fn pack_roots(
    roots: Vec<InputRoot>,
    output: &Path,
    options: &PackOptions,
    preview: bool,
    progress: &dyn Fn(u64, u64) -> Result<()>,
    dictionary: Option<&[u8]>,
) -> Result<()> {
    if !matches!(options.compression_level, 1 | 3 | 15) {
        return Err(Error::Policy("compression level must be 1, 3, or 15"));
    }
    let target = Output::new(output)?;
    for root in &roots {
        root.check_output(&target)?;
    }
    let dictionary = dictionary
        .map(|bytes| DictionaryCompression::new(bytes, options.compression_level))
        .transpose()?;
    stage_archive(
        &target,
        |file| {
            write_archive(
                file,
                roots,
                options.compression_level,
                preview,
                progress,
                dictionary,
            )
        },
        |reader, total| {
            if reader.has_zstd_dictionary() {
                reader.verify_full()?;
            }
            progress(total, total)
        },
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn injected_staging_failures_never_publish() {
        let temp = tempfile::tempdir().unwrap();
        let target = Output::new(&temp.path().canonicalize().unwrap().join("archive")).unwrap();
        for kind in [
            io::ErrorKind::Interrupted,
            io::ErrorKind::StorageFull,
            io::ErrorKind::WriteZero,
        ] {
            let error = stage_archive(
                &target,
                |file| {
                    file.write_all(&[0u8; 64])?;
                    Err(io::Error::from(kind).into())
                },
                |_, _| Ok(()),
            )
            .unwrap_err();
            assert!(matches!(error, Error::Io(e) if e.kind() == kind));
            assert!(!target.path.exists());
            assert_eq!(std::fs::read_dir(&target.parent).unwrap().count(), 0);
        }
    }

    #[test]
    fn modified_open_handle_is_detected() {
        let mut file = tempfile::tempfile().unwrap();
        let stamp = Stamp::read(&FsMetadata::from_file(&file).unwrap()).unwrap();
        file.write_all(b"changed").unwrap();
        assert!(matches!(
            stamp.check(&FsMetadata::from_file(&file).unwrap()),
            Err(Error::Policy(_))
        ));
    }
}
