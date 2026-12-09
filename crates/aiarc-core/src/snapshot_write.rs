//! Local append, recovery and compaction for 0.2 snapshot archives.

use crate::codec::decode_chunk;
use crate::fsutil::{Output, open_regular_nofollow, physical_dir, publication_error};
use crate::snapshot::{GenerationInfo, SnapshotArchive, SnapshotView};
use crate::writer::stage_archive;
use crate::{ArchiveReader, Error, LocalFile, ReadAt, ReadLimits, Result};
use aiarc_format::snapshot::{
    FRAME_RECORD_LEN, FrameDirectory, FrameHeader, MAX_CHAIN_INDEX_BYTES, MAX_FRAME_INDEX_BYTES,
    MAX_GENERATIONS, encode_commit_footer, encode_snapshot_header, parse_virtual_metadata,
};
use aiarc_format::{ChunkRecord, HEADER_LEN, Metadata, encode_metadata};
use cap_fs_ext::MetadataExt;
use cap_std::fs::{Dir, OpenOptions};
use serde::Serialize;
use std::collections::HashMap;
use std::ffi::{OsStr, OsString};
use std::fs::{File, TryLockError};
use std::io::{self, Seek, SeekFrom, Write};
use std::ops::Range;
use std::path::Path;

const BUFFER_BYTES: usize = 1 << 20;

struct LockedSnapshot {
    parent: Dir,
    name: OsString,
    file: File,
    identity: (u64, u64),
}

fn open_snapshot_file(parent: &Dir, name: &OsStr, writable: bool) -> Result<cap_std::fs::File> {
    let mut options = OpenOptions::new();
    options.write(writable);
    let file = open_regular_nofollow(parent, name, options)?;
    if file.metadata()?.nlink() != 1 {
        return Err(Error::Policy(
            "snapshot requires a singly linked regular file",
        ));
    }
    Ok(file)
}

impl LockedSnapshot {
    fn open(path: &Path, writable: bool) -> Result<Self> {
        let name = path
            .file_name()
            .ok_or(Error::Policy("snapshot must name a file"))?
            .to_owned();
        let parent = physical_dir(
            path.parent()
                .filter(|parent| !parent.as_os_str().is_empty())
                .unwrap_or(Path::new(".")),
        )?;
        let handle = open_snapshot_file(&parent, &name, writable)?;
        let metadata = handle.metadata()?;
        let file = handle.into_std();
        let lock = if writable {
            file.try_lock()
        } else {
            file.try_lock_shared()
        };
        match lock {
            Ok(()) => {}
            Err(TryLockError::WouldBlock) => {
                return Err(Error::Policy("snapshot is locked by another writer"));
            }
            Err(TryLockError::Error(error)) => return Err(error.into()),
        }
        let locked = Self {
            parent,
            name,
            file,
            identity: (metadata.dev(), metadata.ino()),
        };
        locked.check_name()?;
        Ok(locked)
    }

    fn check_name(&self) -> Result<()> {
        let metadata = open_snapshot_file(&self.parent, &self.name, false)?.metadata()?;
        if (metadata.dev(), metadata.ino()) != self.identity {
            return Err(Error::Policy("snapshot path changed while locked"));
        }
        Ok(())
    }

    fn reader(&self) -> Result<SnapshotArchive<LocalFile>> {
        SnapshotArchive::open(LocalFile::from_file(self.file.try_clone()?)?)
    }
}

fn open_basic(path: &Path) -> Result<ArchiveReader<LocalFile>> {
    let input = ArchiveReader::open_with_limits(
        LocalFile::open(path)?,
        ReadLimits {
            metadata_bytes: MAX_FRAME_INDEX_BYTES,
            cache_bytes: 8 << 20,
            ..ReadLimits::default()
        },
    )?;
    if input.has_zstd_dictionary() {
        return Err(Error::Unsupported(
            "snapshot input cannot use a Zstandard dictionary",
        ));
    }
    let inspection = input.inspect()?;
    if inspection.profile != "Basic" || !inspection.warnings.is_empty() {
        return Err(Error::Unsupported("snapshot input must be plain Basic 0.1"));
    }
    input.verify_full()?;
    Ok(input)
}

struct Plan {
    info: GenerationInfo,
    header: [u8; FRAME_RECORD_LEN],
    metadata: Vec<u8>,
    chunk_map: Vec<u8>,
    directory: [u8; FRAME_RECORD_LEN],
    footer: [u8; FRAME_RECORD_LEN],
    new_chunks: Vec<usize>,
}

#[derive(Clone, Copy)]
struct FrameState {
    start: u64,
    generation: u64,
    parent_footer_digest: [u8; 32],
    index_bytes_total: u64,
}

impl FrameState {
    const FIRST: Self = Self {
        start: HEADER_LEN as u64,
        generation: 1,
        parent_footer_digest: [0; 32],
        index_bytes_total: 0,
    };

    fn next(self, plan: &Plan) -> Self {
        Self {
            start: plan.info.committed_end,
            generation: self.generation + 1,
            parent_footer_digest: *blake3::hash(&plan.footer).as_bytes(),
            index_bytes_total: self.index_bytes_total
                + plan.metadata.len() as u64
                + plan.chunk_map.len() as u64,
        }
    }
}

fn verified_chunk(reader: &impl ReadAt, record: &ChunkRecord) -> Result<Vec<u8>> {
    let mut stored = vec![0; record.stored_len as usize];
    reader.read_exact_at(record.stored_offset, &mut stored)?;
    decode_chunk(&stored, record)
}

impl Plan {
    fn build(
        input: &ArchiveReader<LocalFile>,
        snapshot: Option<&SnapshotArchive<LocalFile>>,
    ) -> Result<Self> {
        let previous = snapshot.map(SnapshotArchive::latest_for_write);
        let frame = snapshot.map_or(FrameState::FIRST, |snapshot| {
            let previous = snapshot.latest_for_write();
            FrameState {
                start: previous.info.committed_end,
                generation: previous.info.generation + 1,
                parent_footer_digest: previous.footer_digest,
                index_bytes_total: snapshot.index_bytes_total(),
            }
        });
        if frame.generation > MAX_GENERATIONS {
            return Err(Error::Limit(
                "snapshot generation count; compact retained history",
            ));
        }
        let map_bytes = input.chunks().len() as u64 * 8;
        if input.inspect()?.metadata_size + map_bytes > MAX_FRAME_INDEX_BYTES {
            return Err(Error::Limit("snapshot metadata and chunk map"));
        }

        let old_reader = snapshot.map(|snap| snap.view(None)).transpose()?;
        let mut old_positions = HashMap::new();
        if let Some(reader) = &old_reader {
            for (index, chunk) in reader.chunks().iter().enumerate() {
                old_positions.insert((chunk.digest, chunk.raw_len), index);
            }
        }

        let mut chunk_map = Vec::with_capacity(map_bytes as usize);
        let mut metadata = Metadata {
            files: input.files().to_vec(),
            chunks: Vec::with_capacity(input.chunks().len()),
        };
        let mut new_chunks = Vec::new();
        let data_start = frame.start + FRAME_RECORD_LEN as u64;
        let mut physical = data_start;
        let mut virtual_offset = HEADER_LEN as u64;
        for (index, chunk) in input.chunks().iter().enumerate() {
            let mut record = chunk.clone();
            let offset = if let Some(&old_index) = old_positions.get(&(chunk.digest, chunk.raw_len))
            {
                let reader = old_reader
                    .as_ref()
                    .expect("old positions only populated with a parent");
                let old = &reader.chunks()[old_index];
                if verified_chunk(input.source(), chunk)? != verified_chunk(reader.source(), old)? {
                    return Err(Error::Invalid("snapshot chunk digest collision"));
                }
                record.codec_id = old.codec_id;
                record.stored_len = old.stored_len;
                previous
                    .expect("old positions only populated with a parent")
                    .physical_offsets[old_index]
            } else {
                new_chunks.push(index);
                let offset = physical;
                physical += u64::from(chunk.stored_len);
                offset
            };
            record.stored_offset = virtual_offset;
            virtual_offset += u64::from(record.stored_len);
            chunk_map.extend(offset.to_le_bytes());
            metadata.chunks.push(record);
        }
        Self::from_data(
            frame,
            metadata,
            chunk_map,
            new_chunks,
            physical - data_start,
        )
    }

    fn remap(
        input: &ArchiveReader<SnapshotView<'_, LocalFile>>,
        frame: FrameState,
        previous_offsets: &mut HashMap<u64, u64>,
    ) -> Result<Self> {
        let count = input.chunks().len();
        let mut chunk_map = Vec::with_capacity(count * 8);
        let mut new_chunks = Vec::new();
        let mut offsets = HashMap::with_capacity(count);
        let data_start = frame.start + FRAME_RECORD_LEN as u64;
        let mut physical = data_start;
        for (index, (chunk, source_offset)) in input
            .chunks()
            .iter()
            .zip(input.source().physical_offsets())
            .enumerate()
        {
            // Source mapping validation already binds reused offsets to the
            // identical descriptor in the previous generation. Preserve that
            // relationship and the original codec while translating offsets.
            let offset = match previous_offsets.get(&source_offset) {
                Some(&existing) => existing,
                None => {
                    new_chunks.push(index);
                    let offset = physical;
                    physical += u64::from(chunk.stored_len);
                    offset
                }
            };
            offsets.insert(source_offset, offset);
            chunk_map.extend(offset.to_le_bytes());
        }
        *previous_offsets = offsets;
        Self::from_data(
            frame,
            Metadata {
                files: input.files().to_vec(),
                chunks: input.chunks().to_vec(),
            },
            chunk_map,
            new_chunks,
            physical - data_start,
        )
    }

    fn from_data(
        frame: FrameState,
        metadata: Metadata,
        chunk_map: Vec<u8>,
        new_chunks: Vec<usize>,
        data_len: u64,
    ) -> Result<Self> {
        let logical_bytes = metadata.files.iter().map(|file| file.size).sum();
        let logical_files = metadata.files.iter().filter(|file| file.kind == 0).count();
        let map_count = metadata.chunks.len() as u64;
        let metadata = encode_metadata(&metadata)?;
        let index_bytes = metadata.len() as u64 + chunk_map.len() as u64;
        if frame.index_bytes_total + index_bytes > MAX_CHAIN_INDEX_BYTES {
            return Err(Error::Limit(
                "snapshot total metadata; compact retained history",
            ));
        }
        let header = FrameHeader {
            generation: frame.generation,
            parent_footer_offset: if frame.generation == 1 {
                0
            } else {
                frame.start - FRAME_RECORD_LEN as u64
            },
            parent_footer_digest: frame.parent_footer_digest,
            data_len,
            metadata_len: metadata.len() as u64,
            map_count,
        };
        let layout = header.layout(frame.start)?;
        let metadata_digest = *blake3::hash(&metadata).as_bytes();
        // The snapshot metadata work budget is tighter than Basic 0.1's.
        parse_virtual_metadata(&metadata, &metadata_digest)?;
        let directory = FrameDirectory {
            metadata_digest,
            map_digest: *blake3::hash(&chunk_map).as_bytes(),
        }
        .encode(&layout);
        let info = GenerationInfo {
            generation: frame.generation,
            start: frame.start,
            committed_end: layout.end,
            appended_data_bytes: header.data_len,
            logical_files,
            logical_bytes,
        };
        let header = header.encode();
        let footer = encode_commit_footer(&header, &directory, &layout, frame.generation);
        Ok(Self {
            info,
            header,
            metadata,
            chunk_map,
            directory,
            footer,
            new_chunks,
        })
    }

    fn write_body(&self, output: &mut File, input: &ArchiveReader<impl ReadAt>) -> Result<()> {
        output.seek(SeekFrom::Start(self.info.start))?;
        output.write_all(&self.header)?;
        let mut stored = Vec::new();
        for &index in &self.new_chunks {
            let chunk = &input.chunks()[index];
            stored.resize(chunk.stored_len as usize, 0);
            input
                .source()
                .read_exact_at(chunk.stored_offset, &mut stored)?;
            // Verify the exact bytes about to be published, even on filesystems
            // where a write may not immediately change the source timestamp.
            decode_chunk(&stored, chunk)?;
            output.write_all(&stored)?;
        }
        output.write_all(&self.metadata)?;
        output.write_all(&self.chunk_map)?;
        output.write_all(&self.directory)?;
        input.check_identity()?;
        output.sync_all()?;
        Ok(())
    }

    fn commit(&self, output: &mut File) -> Result<()> {
        let footer_start = self.info.committed_end - FRAME_RECORD_LEN as u64;
        if output.stream_position()? != footer_start || output.metadata()?.len() != footer_start {
            return Err(Error::Policy("snapshot length changed before commit"));
        }
        // Publishing is the final footer write. A length-short suffix is
        // recoverable. Once the footer exists, a sync error can be ambiguous.
        output.write_all(&self.footer)?;
        output.sync_all().map_err(|error| {
            io::Error::new(
                error.kind(),
                format!("snapshot footer written; final sync failed: {error}"),
            )
        })?;
        Ok(())
    }
}

fn copy_range(
    source: &impl ReadAt,
    range: Range<u64>,
    output: &mut File,
    buffer: &mut [u8],
) -> Result<()> {
    let mut offset = range.start;
    while offset < range.end {
        let count = (range.end - offset).min(buffer.len() as u64) as usize;
        source.read_exact_at(offset, &mut buffer[..count])?;
        output.write_all(&buffer[..count])?;
        offset += count as u64;
    }
    Ok(())
}

fn stage_snapshot<T>(
    target: &Output,
    write: impl FnOnce(&mut File) -> Result<T>,
    validate: impl FnOnce(&SnapshotArchive<LocalFile>) -> Result<()>,
) -> Result<T> {
    let mut staging = tempfile::Builder::new()
        .prefix(".aiarc-snapshot-")
        .tempfile_in(&target.parent)?;
    staging.write_all(&encode_snapshot_header())?;
    let result = write(staging.as_file_mut())?;
    let staged = SnapshotArchive::open(LocalFile::from_file(staging.as_file().try_clone()?)?)?;
    validate(&staged)?;
    drop(staged);
    staging
        .persist_noclobber(&target.path)
        .map_err(|error| publication_error(error.error))?;
    target.sync_parent()?;
    Ok(result)
}

/// Start a new 0.2 archive from a previously created, verified Basic archive.
pub fn create(basic: &Path, output: &Path) -> Result<GenerationInfo> {
    let target = Output::new(output)?;
    let input = open_basic(basic)?;
    let plan = Plan::build(&input, None)?;
    stage_snapshot(
        &target,
        |file| {
            plan.write_body(file, &input)?;
            plan.commit(file)?;
            Ok(plan.info)
        },
        SnapshotArchive::verify_full,
    )
}

/// Append one complete input state. Only new stored chunks are copied.
pub fn append(path: &Path, basic: &Path) -> Result<GenerationInfo> {
    let mut locked = LockedSnapshot::open(path, true)?;
    let snapshot = locked.reader()?;
    if snapshot.recovery_bytes() != 0 {
        return Err(Error::Policy(
            "incomplete snapshot update; recover before appending",
        ));
    }
    let input = open_basic(basic)?;
    let plan = Plan::build(&input, Some(&snapshot))?;
    snapshot.check_identity()?;
    locked.check_name()?;
    plan.write_body(&mut locked.file, &input)?;
    locked.check_name()?;
    plan.commit(&mut locked.file)?;
    locked.check_name()?;
    Ok(plan.info)
}

/// Explicitly remove an incomplete suffix after verifying the active generation.
pub fn recover(path: &Path) -> Result<u64> {
    let locked = LockedSnapshot::open(path, true)?;
    let archive = locked.reader()?;
    let removed = archive.recovery_bytes();
    if removed != 0 {
        archive.view(None)?.verify_full()?;
        archive.check_identity()?;
        locked.check_name()?;
        locked.file.set_len(archive.committed_end())?;
        locked.file.sync_all()?;
        locked.check_name()?;
    }
    Ok(removed)
}

#[derive(Debug, Serialize)]
pub struct CompactionGeneration {
    pub source_generation: u64,
    pub output_generation: u64,
}

#[derive(Debug, Serialize)]
pub struct CompactionInfo {
    pub source_bytes: u64,
    pub output_bytes: u64,
    pub generations: Vec<CompactionGeneration>,
}

/// Verify a committed history and retain its latest `keep_last` generations in a new 0.2 file.
/// The new history starts at generation 1. The open input is held under a shared writer lock.
pub fn compact(path: &Path, keep_last: u64, output: &Path) -> Result<CompactionInfo> {
    let target = Output::new(output)?;
    let locked = LockedSnapshot::open(path, false)?;
    let archive = locked.reader()?;
    if archive.recovery_bytes() != 0 {
        return Err(Error::Policy(
            "incomplete snapshot update; recover before compacting",
        ));
    }
    let count = archive.history().len() as u64;
    if !(1..=count).contains(&keep_last) {
        return Err(Error::Policy(
            "keep-last must be between 1 and the source generation count",
        ));
    }
    let first = count - keep_last + 1;
    stage_snapshot(
        &target,
        |file| {
            let mut frame = FrameState::FIRST;
            let mut offsets = HashMap::new();
            let mut generations = Vec::with_capacity(keep_last as usize);
            for generation in archive.history() {
                let input = archive.view(Some(generation.generation))?;
                input.verify_full()?;
                if generation.generation < first {
                    continue;
                }
                let plan = Plan::remap(&input, frame, &mut offsets)?;
                plan.write_body(file, &input)?;
                plan.commit(file)?;
                generations.push(CompactionGeneration {
                    source_generation: generation.generation,
                    output_generation: frame.generation,
                });
                frame = frame.next(&plan);
            }
            Ok(CompactionInfo {
                source_bytes: archive.committed_end(),
                output_bytes: frame.start,
                generations,
            })
        },
        |staged| {
            staged.verify_full()?;
            archive.check_identity()?;
            locked.check_name()
        },
    )
}

/// Publish a standalone, compact Basic 0.1 file for the selected generation.
pub fn export(path: &Path, generation: Option<u64>, output: &Path) -> Result<()> {
    let target = Output::new(output)?;
    let archive = SnapshotArchive::open(LocalFile::open(path)?)?;
    let selected = archive.view(generation)?;
    let source = selected.source();
    stage_archive(
        &target,
        |file| {
            let mut buffer = vec![0; BUFFER_BYTES];
            copy_range(source, 0..source.len()?, file, &mut buffer)?;
            Ok(0)
        },
        |staged, _| {
            staged.verify_full()?;
            archive.check_identity()
        },
    )
}
