//! Archive-side limits and original-file references shared by the media probes.
use aiarc_core::{ArchiveReader, Error, FileRecord, LocalFile, ReadLimits, Result};
use aiarc_intelligence::Locator;
use serde::Serialize;
use std::path::Path;
use std::time::Instant;

pub(crate) const MAX_QUERIES: usize = 32;
pub(crate) const TOP: usize = 5;

pub(crate) const IMAGE_LIMITS: IndexLimits = IndexLimits {
    extensions: &["png", "jpg", "jpeg"],
    file_bytes: 4 << 20,
    index_bytes: 64 << 20,
    candidates: 128,
};

pub(crate) struct IndexLimits {
    pub(crate) extensions: &'static [&'static str],
    pub(crate) file_bytes: u64,
    pub(crate) index_bytes: u64,
    pub(crate) candidates: usize,
}

pub(crate) struct IndexedFile<'a, T> {
    pub(crate) file: &'a FileRecord,
    pub(crate) value: T,
}

#[derive(Default, Serialize)]
pub(crate) struct Coverage {
    candidates: usize,
    indexed: usize,
    invalid: usize,
    limited: usize,
    original_bytes_read: u64,
    #[serde(skip_serializing_if = "is_zero")]
    unlabeled: usize,
}

fn is_zero(count: &usize) -> bool {
    *count == 0
}

#[derive(Serialize)]
pub(crate) struct OriginalRef<'a> {
    file_id: u64,
    path: &'a str,
    source_digest: String,
    locator: Locator,
}

impl<'a> OriginalRef<'a> {
    pub(crate) fn new(file: &'a FileRecord) -> Result<Self> {
        let digest = file
            .content_digest
            .ok_or(Error::Invalid("missing original digest"))?;
        Ok(Self {
            file_id: file.id,
            path: &file.path,
            source_digest: blake3::Hash::from(digest).to_hex().to_string(),
            locator: Locator {
                kind: "byte_range".into(),
                start: 0,
                end: file.size,
            },
        })
    }
}

pub(crate) fn check_deadline(deadline: Instant) -> Result<()> {
    if Instant::now() >= deadline {
        Err(Error::Limit("media-search trial time"))
    } else {
        Ok(())
    }
}

pub(crate) fn open_archive(path: &Path) -> Result<ArchiveReader<LocalFile>> {
    let limits = ReadLimits {
        metadata_bytes: 8 << 20,
        cache_bytes: 16 << 20,
        ..ReadLimits::default()
    };
    ArchiveReader::open_with_memory_limit(LocalFile::open(path)?, limits, 32 << 20)
}

fn media_candidate(file: &FileRecord, extensions: &[&str]) -> bool {
    file.kind == 0
        && file.path.rsplit_once('.').is_some_and(|(_, ext)| {
            extensions
                .iter()
                .any(|expected| ext.eq_ignore_ascii_case(expected))
        })
}

pub(crate) fn build_index<T>(
    reader: &ArchiveReader<LocalFile>,
    limits: IndexLimits,
    deadline: Instant,
    mut derive: impl FnMut(&FileRecord, &[u8]) -> Result<Option<T>>,
) -> Result<(Vec<IndexedFile<'_, T>>, Coverage)> {
    let mut indexed = Vec::new();
    let mut coverage = Coverage::default();
    for file in reader
        .files()
        .iter()
        .filter(|file| media_candidate(file, limits.extensions))
    {
        coverage.candidates += 1;
        if coverage.candidates > limits.candidates
            || file.size > limits.file_bytes
            || file.size > limits.index_bytes - coverage.original_bytes_read
        {
            coverage.limited += 1;
            continue;
        }
        check_deadline(deadline)?;
        let mut bytes = Vec::with_capacity(file.size as usize);
        reader.copy_file_to(&file.path, &mut bytes)?;
        coverage.original_bytes_read += file.size;
        match derive(file, &bytes) {
            Ok(Some(value)) => indexed.push(IndexedFile { file, value }),
            Ok(None) => coverage.unlabeled += 1,
            Err(Error::Invalid(_)) => coverage.invalid += 1,
            Err(Error::Limit(_)) => coverage.limited += 1,
            Err(error) => return Err(error),
        }
    }
    coverage.indexed = indexed.len();
    Ok((indexed, coverage))
}
