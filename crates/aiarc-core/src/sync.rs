//! Offline differential transfer of standalone Basic archives.

use crate::fsutil::Output;
use crate::snapshot::{SnapshotArchive, is_snapshot_header};
use crate::sync_store::LocalStore;
use crate::writer::stage_archive;
use crate::{ArchiveReader, Error, LocalFile, ReadAt, ReadLimits, Result};
use aiarc_format::{FOOTER_LEN, HEADER_LEN};
use blake3::{Hash, Hasher};
use serde::Serialize;
use std::collections::{HashMap, hash_map::Entry};
use std::io::{self, Write};
use std::ops::Range;
use std::path::Path;

const MAGIC: &[u8; 8] = b"AIARCS01";
const MANIFEST_HEADER: usize = 92;
const PIECE_BYTES: usize = 36;
const MAX_PIECES: usize = 16_384;
const MAX_MANIFEST: usize = MANIFEST_HEADER + PIECE_BYTES * MAX_PIECES;
const MAX_BLOB: usize = 1 << 20;
const MAX_ARCHIVE: u64 = 256 << 20;
const MAX_LOGICAL: u64 = 512 << 20;
const MAX_METADATA: u64 = 16 << 20;
const MAX_REVISIONS: u64 = 256;
const MAX_COMPACT_REFERENCES: usize = 262_144;
const MAX_COMPACT_BYTES: u64 = 8 << 30;
const ZERO_HASH: [u8; 32] = [0; 32];

#[derive(Serialize)]
pub struct PushReport {
    pub schema_version: u8,
    pub manifest: String,
    pub previous_manifest: Option<String>,
    pub revision: u64,
    pub archive_bytes: u64,
    pub objects_written: usize,
    pub objects_reused: usize,
    pub bytes_written: u64,
}

#[derive(Serialize)]
pub struct PullReport {
    pub schema_version: u8,
    pub manifest: String,
    pub revision: u64,
    pub archive_bytes: u64,
}

#[derive(Serialize)]
pub struct CompactReport {
    pub schema_version: u8,
    pub manifest: Option<String>,
    pub revisions: u64,
    pub objects_written: usize,
    pub bytes_written: u64,
    pub omitted_objects: usize,
    pub omitted_bytes: u64,
    pub ignored_entries: usize,
}

struct Piece {
    digest: Hash,
    bytes: u32,
}

struct Manifest {
    revision: u64,
    parent: Option<Hash>,
    archive_bytes: u64,
    archive_digest: Hash,
    pieces: Vec<Piece>,
}

impl Manifest {
    fn encode(&self) -> Vec<u8> {
        let mut bytes = Vec::with_capacity(MANIFEST_HEADER + PIECE_BYTES * self.pieces.len());
        bytes.extend_from_slice(MAGIC);
        bytes.extend_from_slice(&self.revision.to_le_bytes());
        let parent = self.parent.as_ref().map_or(&ZERO_HASH, Hash::as_bytes);
        bytes.extend_from_slice(parent);
        bytes.extend_from_slice(&self.archive_bytes.to_le_bytes());
        bytes.extend_from_slice(self.archive_digest.as_bytes());
        bytes.extend_from_slice(&(self.pieces.len() as u32).to_le_bytes());
        for piece in &self.pieces {
            bytes.extend_from_slice(piece.digest.as_bytes());
            bytes.extend_from_slice(&piece.bytes.to_le_bytes());
        }
        bytes
    }

    fn load(store: &LocalStore, token: Hash) -> Result<Self> {
        let bytes = store.get(token, MAX_MANIFEST)?;
        let Some((header, records)) = bytes.split_at_checked(MANIFEST_HEADER) else {
            return Err(Error::Invalid("truncated sync manifest"));
        };
        if field::<8>(header, 0) != *MAGIC {
            return Err(Error::Invalid("invalid sync manifest magic"));
        }
        let revision = u64::from_le_bytes(field(header, 8));
        let parent = field(header, 16);
        if !(1..=MAX_REVISIONS).contains(&revision) || (revision == 1) != (parent == ZERO_HASH) {
            return Err(Error::Invalid("invalid sync manifest revision or parent"));
        }
        let archive_bytes = u64::from_le_bytes(field(header, 48));
        archive_size(archive_bytes)?;
        let count = u32::from_le_bytes(field(header, 88)) as usize;
        if !(1..=MAX_PIECES).contains(&count) || records.len() != count * PIECE_BYTES {
            return Err(Error::Invalid("invalid sync manifest object count"));
        }
        let mut pieces = Vec::with_capacity(count);
        let mut total = 0;
        for record in records.as_chunks::<PIECE_BYTES>().0 {
            let bytes = u32::from_le_bytes(field(record, 32));
            if !(1..=MAX_BLOB as u32).contains(&bytes) {
                return Err(Error::Invalid("invalid sync manifest object size"));
            }
            total += u64::from(bytes);
            pieces.push(Piece {
                digest: Hash::from_bytes(field(record, 0)),
                bytes,
            });
        }
        if total != archive_bytes {
            return Err(Error::Invalid("sync manifest archive length mismatch"));
        }
        Ok(Self {
            revision,
            parent: (parent != ZERO_HASH).then_some(Hash::from_bytes(parent)),
            archive_bytes,
            archive_digest: Hash::from_bytes(field(header, 56)),
            pieces,
        })
    }
}

// Only used after the fixed-size header or record length has been checked.
fn field<const SIZE: usize>(bytes: &[u8], offset: usize) -> [u8; SIZE] {
    bytes[offset..offset + SIZE]
        .try_into()
        .expect("fixed manifest field")
}

fn parse_token(token: &str) -> Result<Hash> {
    let invalid = Error::Policy("expected a lowercase BLAKE3 manifest digest");
    let hash = Hash::from_hex(token).map_err(|_| Error::Policy("invalid manifest digest"))?;
    if token != hash.to_hex().as_str() || hash.as_bytes() == &ZERO_HASH {
        return Err(invalid);
    }
    Ok(hash)
}

fn archive_size(bytes: u64) -> Result<()> {
    if bytes < (HEADER_LEN + FOOTER_LEN) as u64 {
        return Err(Error::Invalid("truncated sync archive"));
    }
    if bytes > MAX_ARCHIVE {
        return Err(Error::Limit("sync archive size"));
    }
    Ok(())
}

fn basic_reader<R: ReadAt>(source: R) -> Result<ArchiveReader<R>> {
    archive_size(source.len()?)?;
    let reader = ArchiveReader::open_with_limits(
        source,
        ReadLimits {
            archive_bytes: MAX_ARCHIVE,
            metadata_bytes: MAX_METADATA,
            cache_bytes: 8 << 20,
            ..ReadLimits::default()
        },
    )?;
    let inspection = reader.inspect()?;
    if inspection.profile != "Basic" || !inspection.warnings.is_empty() {
        return Err(Error::Policy(
            "sync requires a Basic archive without unknown extensions",
        ));
    }
    if inspection.logical_size > MAX_LOGICAL {
        return Err(Error::Limit("sync logical size"));
    }
    Ok(reader)
}

/// Create a new offline store. Existing paths are left intact.
pub fn init(store: &Path) -> Result<()> {
    LocalStore::init(store)
}

/// Read the committed manifest token, if initialized with at least one revision.
pub fn head(store: &Path) -> Result<Option<String>> {
    Ok(LocalStore::open(store)?
        .head()?
        .map(|hash| hash.to_string()))
}

/// Commit a Basic file or a standalone projection of a complete Snapshot generation.
pub fn push(
    store: &Path,
    source: &Path,
    expected: Option<&str>,
    generation: Option<u64>,
) -> Result<PushReport> {
    let expected = expected.map(parse_token).transpose()?;
    let store = LocalStore::open(store)?;
    if store.head()? != expected {
        return Err(Error::Policy(
            "sync HEAD does not match the expected manifest",
        ));
    }
    let revision = expected.map_or(Ok(1), |parent| {
        let previous = Manifest::load(&store, parent)?;
        if previous.revision == MAX_REVISIONS {
            return Err(Error::Limit("sync revision history"));
        }
        Ok(previous.revision + 1)
    })?;
    let source = LocalFile::open(source)?;
    let mut header = [0; HEADER_LEN];
    source.read_exact_at(0, &mut header)?;
    if is_snapshot_header(&header) {
        let snapshot = SnapshotArchive::open(source)?;
        if snapshot.recovery_bytes() != 0 {
            return Err(Error::Policy("recover the snapshot before syncing it"));
        }
        upload(
            &store,
            basic_reader(snapshot.source_for_generation(generation)?)?,
            expected,
            revision,
        )
    } else {
        if generation.is_some() {
            return Err(Error::Policy("--generation requires a Snapshot archive"));
        }
        upload(&store, basic_reader(source)?, expected, revision)
    }
}

#[derive(Default)]
struct Transfer {
    written: usize,
    reused: usize,
    bytes: u64,
}

impl Transfer {
    fn put(&mut self, store: &LocalStore, bytes: &[u8]) -> Result<Hash> {
        let (digest, created) = store.put(bytes)?;
        if created {
            self.written += 1;
            self.bytes += bytes.len() as u64;
        } else {
            self.reused += 1;
        }
        Ok(digest)
    }
}

fn blob_ranges(range: Range<u64>) -> impl Iterator<Item = Range<u64>> {
    let end = range.end;
    range
        .step_by(MAX_BLOB)
        .map(move |start| start..end.min(start + MAX_BLOB as u64))
}

fn upload(
    store: &LocalStore,
    reader: ArchiveReader<impl ReadAt>,
    parent: Option<Hash>,
    revision: u64,
) -> Result<PushReport> {
    let source = reader.source();
    let archive_bytes = source.len()?;
    let data = reader.data_range();
    let count = data.start.div_ceil(MAX_BLOB as u64)
        + reader.chunks().len() as u64
        + (archive_bytes - data.end).div_ceil(MAX_BLOB as u64);
    if count > MAX_PIECES as u64 {
        return Err(Error::Limit("sync object count"));
    }
    let chunks = reader.chunks().iter().map(|chunk| {
        let offset = chunk.stored_offset;
        offset..offset + u64::from(chunk.stored_len)
    });
    let mut transfer = Transfer::default();
    let mut hasher = Hasher::new();
    let mut pieces = Vec::with_capacity(count as usize);
    let mut buffer = vec![0; MAX_BLOB];
    for range in blob_ranges(0..data.start)
        .chain(chunks)
        .chain(blob_ranges(data.end..archive_bytes))
    {
        let length = (range.end - range.start) as usize;
        let bytes = &mut buffer[..length];
        source.read_exact_at(range.start, bytes)?;
        hasher.update(bytes);
        pieces.push(Piece {
            digest: transfer.put(store, bytes)?,
            bytes: length as u32,
        });
    }
    let manifest = Manifest {
        revision,
        parent,
        archive_bytes,
        archive_digest: hasher.finalize(),
        pieces,
    };
    let token = transfer.put(store, &manifest.encode())?;
    basic_reader(ManifestView::new(store, &manifest))?.verify_full()?;
    source.check_identity()?;
    store.compare_and_swap_head(parent, token)?;
    Ok(PushReport {
        schema_version: 1,
        manifest: token.to_string(),
        previous_manifest: parent.map(|hash| hash.to_string()),
        revision,
        archive_bytes,
        objects_written: transfer.written,
        objects_reused: transfer.reused,
        bytes_written: transfer.bytes,
    })
}

fn committed(store: &LocalStore, requested: Option<Hash>) -> Result<(Hash, Manifest)> {
    let mut token = store
        .head()?
        .ok_or(Error::Policy("sync store has no committed revisions"))?;
    let mut manifest = Manifest::load(store, token)?;
    while requested.is_some_and(|requested| requested != token) {
        token = manifest
            .parent
            .ok_or(Error::Policy("manifest is not in the committed history"))?;
        let parent = Manifest::load(store, token)?;
        validate_parent(manifest.revision, parent.revision)?;
        manifest = parent;
    }
    Ok((token, manifest))
}

fn validate_parent(child: u64, parent: u64) -> Result<()> {
    if parent + 1 != child {
        return Err(Error::Invalid("invalid sync manifest ancestry"));
    }
    Ok(())
}

/// Copy every revision reachable from the initial HEAD into a new local store.
pub fn compact(store: &Path, output: &Path) -> Result<CompactReport> {
    let target = Output::new(output)?;
    let source = LocalStore::open(store)?;
    source.ensure_output_outside(&target)?;
    let head = source.head()?;
    LocalStore::stage(&target, |dest| {
        let mut copy = CompactCopy::default();
        let mut child = None;
        let mut next = head;
        while let Some(token) = next {
            let manifest = Manifest::load(&source, token)?;
            if let Some(child_revision) = child {
                validate_parent(child_revision, manifest.revision)?;
            }
            copy.copy_revision(&source, dest, token, &manifest)?;
            child = Some(manifest.revision);
            next = manifest.parent;
        }

        let (omitted_objects, omitted_bytes, ignored_entries) = source.omitted(&copy.reachable)?;
        if let Some(head) = head {
            dest.compare_and_swap_head(None, head)?;
        }
        Ok(CompactReport {
            schema_version: 1,
            manifest: head.map(|hash| hash.to_string()),
            revisions: copy.revisions,
            objects_written: copy.reachable.len(),
            bytes_written: copy.bytes_written,
            omitted_objects,
            omitted_bytes,
            ignored_entries,
        })
    })
}

#[derive(Default)]
struct CompactCopy {
    reachable: HashMap<Hash, usize>,
    revisions: u64,
    bytes_written: u64,
    references: usize,
    archive_bytes: u64,
    logical_bytes: u64,
}

impl CompactCopy {
    fn copy_revision(
        &mut self,
        source: &LocalStore,
        dest: &LocalStore,
        token: Hash,
        manifest: &Manifest,
    ) -> Result<()> {
        self.references += 1 + manifest.pieces.len();
        self.archive_bytes += manifest.archive_bytes;
        if self.references > MAX_COMPACT_REFERENCES || self.archive_bytes > MAX_COMPACT_BYTES {
            return Err(Error::Limit("sync compact history size"));
        }
        let encoded = manifest.encode();
        self.copy_object(dest, token, encoded.len(), || Ok(encoded))?;
        for piece in &manifest.pieces {
            self.copy_object(dest, piece.digest, piece.bytes as usize, || {
                read_piece(source, piece)
            })?;
        }

        let reader = basic_reader(ManifestView::new(dest, manifest))?;
        self.logical_bytes += reader.files().iter().map(|file| file.size).sum::<u64>();
        if self.logical_bytes > MAX_COMPACT_BYTES {
            return Err(Error::Limit("sync compact logical size"));
        }
        reader.verify_full()?;
        write_archive_bytes(dest, manifest, io::sink())?;
        self.revisions += 1;
        Ok(())
    }

    fn copy_object(
        &mut self,
        dest: &LocalStore,
        digest: Hash,
        len: usize,
        load: impl FnOnce() -> Result<Vec<u8>>,
    ) -> Result<()> {
        match self.reachable.entry(digest) {
            Entry::Occupied(entry) if *entry.get() == len => Ok(()),
            Entry::Occupied(_) => Err(Error::Invalid("inconsistent sync object lengths")),
            Entry::Vacant(entry) => {
                let (written, created) = dest.put(&load()?)?;
                if digest != written || !created {
                    return Err(Error::Invalid("unexpected sync compact object"));
                }
                entry.insert(len);
                self.bytes_written += len as u64;
                Ok(())
            }
        }
    }
}

/// Restore a verified committed revision using exclusive output publication.
pub fn pull(store: &Path, output: &Path, requested: Option<&str>) -> Result<PullReport> {
    let requested = requested.map(parse_token).transpose()?;
    let output = Output::new(output)?;
    let store = LocalStore::open(store)?;
    let (token, manifest) = committed(&store, requested)?;
    basic_reader(ManifestView::new(&store, &manifest))?;
    stage_archive(
        &output,
        |file| write_archive_bytes(&store, &manifest, file),
        |reader, _| reader.verify_full(),
    )?;
    Ok(PullReport {
        schema_version: 1,
        manifest: token.to_string(),
        revision: manifest.revision,
        archive_bytes: manifest.archive_bytes,
    })
}

fn write_archive_bytes(
    store: &LocalStore,
    manifest: &Manifest,
    mut out: impl Write,
) -> Result<u64> {
    let mut hasher = Hasher::new();
    for piece in &manifest.pieces {
        let bytes = read_piece(store, piece)?;
        hasher.update(&bytes);
        out.write_all(&bytes)?;
    }
    if hasher.finalize() != manifest.archive_digest {
        return Err(Error::Invalid("sync archive checksum mismatch"));
    }
    Ok(manifest.archive_bytes)
}

fn read_piece(store: &LocalStore, piece: &Piece) -> Result<Vec<u8>> {
    let bytes = store.get(piece.digest, piece.bytes as usize)?;
    if bytes.len() != piece.bytes as usize {
        return Err(Error::Invalid("sync object length mismatch"));
    }
    Ok(bytes)
}

struct ManifestView<'a> {
    store: &'a LocalStore,
    manifest: &'a Manifest,
    ends: Vec<u64>,
}

impl<'a> ManifestView<'a> {
    fn new(store: &'a LocalStore, manifest: &'a Manifest) -> Self {
        let mut end = 0;
        let ends = manifest
            .pieces
            .iter()
            .map(|piece| {
                end += u64::from(piece.bytes);
                end
            })
            .collect();
        Self {
            store,
            manifest,
            ends,
        }
    }
}

impl ReadAt for ManifestView<'_> {
    fn len(&self) -> Result<u64> {
        Ok(self.manifest.archive_bytes)
    }

    fn read_exact_at(&self, mut offset: u64, mut out: &mut [u8]) -> Result<()> {
        let end = offset
            .checked_add(out.len() as u64)
            .ok_or(Error::Invalid("sync read range overflow"))?;
        if end > self.manifest.archive_bytes {
            return Err(Error::Invalid("sync read exceeds archive length"));
        }
        let mut index = self.ends.partition_point(|end| *end <= offset);
        while !out.is_empty() {
            let piece = &self.manifest.pieces[index];
            let bytes = read_piece(self.store, piece)?;
            let start = self.ends[index] - u64::from(piece.bytes);
            let available = &bytes[(offset - start) as usize..];
            let count = available.len().min(out.len());
            let (next, rest) = out.split_at_mut(count);
            next.copy_from_slice(&available[..count]);
            out = rest;
            offset += count as u64;
            index += 1;
        }
        Ok(())
    }
}
