//! Explicit local index files and bounded searches on ordinary Basic archives.
use super::{
    Evidence, Filters, Locator, SearchIndex, SearchMode, SearchRequest, SearchResponse,
    file_evidence, search::MAX_METADATA_SCAN, vector::LocalModel,
};
use aiarc_core::{ArchiveReader, Error, FileRecord, ReadAt, Result};
use serde::Serialize;
use std::time::{Duration, Instant};
#[cfg(any(unix, windows))]
use {
    super::{Coverage, IndexOptions, build_index, database},
    aiarc_core::LocalFile,
    std::path::Path,
};

// Cache file only, never an archive section. METADATA and extractor/tokenizer
// versions are also checked in the existing verified SQLite image.
#[cfg(any(unix, windows))]
const SIDECAR_MAGIC: &[u8; 8] = b"IADAIDX1";
#[cfg(any(unix, windows))]
const HEADER: usize = 8 + 32 + 32;
const READ_WINDOW: usize = 64 << 10;
const MAX_SCANNED: u64 = 32 << 20;
const MAX_DECODE_WORK: u64 = 64 << 20;
const MAX_SCAN_FILES: usize = 200;

#[cfg(any(unix, windows))]
pub fn build_sidecar<R: ReadAt>(
    reader: &ArchiveReader<R>,
    options: &IndexOptions,
    path: &Path,
) -> Result<(usize, Coverage)> {
    let (payload, coverage) = build_index(reader, options)?;
    let mut header = [0u8; HEADER];
    header[..8].copy_from_slice(SIDECAR_MAGIC);
    header[8..40].copy_from_slice(&reader.directory_digest());
    header[40..].copy_from_slice(blake3::hash(&payload).as_bytes());
    reader.check_identity()?;
    aiarc_core::publish_private_sidecar(path, &header, &payload)?;
    Ok((payload.len() + HEADER, coverage))
}

#[cfg(any(unix, windows))]
pub fn load_sidecar<R: ReadAt>(reader: &ArchiveReader<R>, path: &Path) -> Result<SearchIndex> {
    load_sidecar_metered(reader, path, |_| Ok(()))
}

/// Reserve I/O against this pinned file before the first header or payload read.
#[cfg(any(unix, windows))]
pub fn load_sidecar_metered<R: ReadAt>(
    reader: &ArchiveReader<R>,
    path: &Path,
    before_read: impl FnOnce(u64) -> Result<()>,
) -> Result<SearchIndex> {
    reader.check_identity()?;
    let source = LocalFile::open_nofollow(path)?;
    source.check_private()?;
    let size = usize::try_from(source.len()?).map_err(|_| Error::Limit("local index size"))?;
    let len = size
        .checked_sub(HEADER)
        .ok_or(Error::Invalid("local index header"))?;
    if len > aiarc_core::MAX_INTELLIGENCE_INDEX {
        return Err(Error::Limit("local index size"));
    }
    before_read(size as u64)?;
    let mut header = [0; HEADER];
    source.read_exact_at(0, &mut header)?;
    if header[..8] != *SIDECAR_MAGIC {
        return Err(Error::Invalid("local index format"));
    }
    if header[8..40] != reader.directory_digest() {
        return Err(Error::Unsupported("stale local index identity"));
    }
    let mut payload = vec![0; len];
    source.read_exact_at(HEADER as u64, &mut payload)?;
    if header[40..] != *blake3::hash(&payload).as_bytes() {
        return Err(Error::Invalid("local index payload digest"));
    }
    let index = database::decode(reader, &payload)?;
    reader.check_identity()?;
    source.check_identity()?;
    Ok(index)
}

#[derive(Debug, Default, Serialize)]
pub struct ScopeCoverage {
    pub eligible_files: usize,
    pub target_count_exact: bool,
    pub searched_files: usize,
    pub scanned_bytes: u64,
    pub unsupported_files: usize,
    pub failed_files: usize,
    pub limited_files: usize,
    pub unindexed_files: usize,
    pub complete: bool,
    pub stopped_by: Option<&'static str>,
}

pub struct ScanBudget {
    max_bytes: u64,
    max_files: usize,
    deadline: Instant,
    bytes: u64,
    files: usize,
    decode_work: u64,
}
impl Default for ScanBudget {
    fn default() -> Self {
        Self::new(
            MAX_SCANNED,
            MAX_SCAN_FILES,
            Instant::now() + Duration::from_secs(30),
        )
    }
}
impl ScanBudget {
    pub fn new(max_bytes: u64, max_files: usize, deadline: Instant) -> Self {
        Self {
            max_bytes: max_bytes.min(MAX_SCANNED),
            max_files: max_files.min(MAX_SCAN_FILES),
            deadline: deadline.min(Instant::now() + Duration::from_secs(30)),
            bytes: 0,
            files: 0,
            decode_work: 0,
        }
    }
    /// Includes attempted reads that subsequently failed. Cache hits still count logical bytes.
    pub fn scanned_bytes(&self) -> u64 {
        self.bytes
    }
}

fn scope<R: ReadAt>(reader: &ArchiveReader<R>, filters: &Filters) -> ScopeCoverage {
    ScopeCoverage {
        eligible_files: reader
            .files()
            .iter()
            .take(MAX_METADATA_SCAN)
            .filter(|f| filters.matches(f))
            .count(),
        target_count_exact: reader.files().len() <= MAX_METADATA_SCAN,
        ..Default::default()
    }
}

pub fn search<R: ReadAt>(
    reader: &ArchiveReader<R>,
    index: &SearchIndex,
    request: &SearchRequest,
    model: Option<&LocalModel>,
    allow_scan: bool,
    budget: &mut ScanBudget,
) -> Result<SearchResponse> {
    request.validate()?;
    index.check_reader(reader)?;
    if request.mode == SearchMode::Literal && allow_scan {
        if request.filters.prefix.is_none() && request.filters.extension.is_none() {
            return Err(Error::Policy(
                "literal scan requires a path prefix or extension",
            ));
        }
        return literal(reader, index, request, budget);
    }
    let mut answer = index.search_with_model(reader, request, model)?;
    if request.mode == SearchMode::Auto
        && answer.mode_used == SearchMode::Metadata
        && index.status == "missing"
    {
        answer
            .warnings
            .push("use_explicit_scoped_literal_to_search_originals");
    }
    let mut coverage = scope(reader, &request.filters);
    if answer.mode_used == SearchMode::Metadata {
        // Metadata search short-circuits on its first unreturned hit.
        coverage.searched_files = answer.metadata_searched;
        coverage.complete =
            coverage.target_count_exact && coverage.eligible_files == coverage.searched_files;
    } else {
        for f in reader
            .files()
            .iter()
            .take(MAX_METADATA_SCAN)
            .filter(|f| request.filters.matches(f))
        {
            match index.docs.get(&f.id).map(|d| d.status.as_str()) {
                Some("indexed") => coverage.searched_files += 1,
                Some("unsupported") => coverage.unsupported_files += 1,
                Some("limited") => coverage.limited_files += 1,
                Some(_) => coverage.failed_files += 1,
                None => coverage.unindexed_files += 1,
            }
        }
        coverage.complete =
            coverage.target_count_exact && coverage.eligible_files == coverage.searched_files;
    }
    if !coverage.complete {
        coverage.stopped_by = Some(if !coverage.target_count_exact {
            "metadata_scan_budget"
        } else if answer.mode_used == SearchMode::Metadata {
            "result_limit"
        } else {
            "partial_index"
        });
    }
    answer.scope_coverage = Some(coverage);
    Ok(answer)
}

fn literal<R: ReadAt>(
    reader: &ArchiveReader<R>,
    index: &SearchIndex,
    request: &SearchRequest,
    budget: &mut ScanBudget,
) -> Result<SearchResponse> {
    let mut answer = SearchResponse::empty(index, request);
    answer.route.push("bounded_original_literal".into());
    answer.integrity.status = "chunks_verified";
    let mut coverage = scope(reader, &request.filters);
    let initial_bytes = budget.bytes;
    for file in reader
        .files()
        .iter()
        .take(MAX_METADATA_SCAN)
        .filter(|f| request.filters.matches(f))
    {
        if Instant::now() >= budget.deadline || budget.files >= budget.max_files {
            coverage.stopped_by = Some("scan_budget");
            break;
        }
        budget.files += 1;
        let mut matches = Vec::new();
        let limit = request.top_k - answer.results.len() + 1;
        let status = scan_file(reader, file, &request.query, limit, budget, &mut matches)?;
        match status {
            FileScan::InvalidText => {
                coverage.unsupported_files += 1;
                continue;
            }
            FileScan::Complete => coverage.searched_files += 1,
            FileScan::Limited => {
                coverage.limited_files += 1;
                coverage.stopped_by = Some("scan_budget");
            }
        }
        for start in matches {
            let mut evidence: Evidence = file_evidence(file);
            evidence.text.clone_from(&request.query);
            evidence.locator = Some(Locator {
                kind: "byte_range".into(),
                start,
                end: start + request.query.len() as u64,
            });
            if !answer.push(evidence)? {
                coverage.stopped_by = Some("result_limit");
                break;
            }
        }
        if coverage.stopped_by.is_some() {
            break;
        }
    }
    if !coverage.target_count_exact {
        coverage.stopped_by.get_or_insert("metadata_scan_budget");
    }
    coverage.scanned_bytes = budget.bytes - initial_bytes;
    coverage.complete = coverage.target_count_exact
        && coverage.searched_files == coverage.eligible_files
        && coverage.stopped_by.is_none();
    if let Some(reason) = coverage.stopped_by {
        answer
            .warnings
            .push("partial_literal_scan_has_no_continuation");
        answer.truncated = true;
        answer.missing.push(reason.into());
    }
    if coverage.unsupported_files > 0 {
        answer.missing.push("unsupported_text".into());
    }
    answer.scope_coverage = Some(coverage);
    answer.estimated_tokens = answer.evidence_bytes.div_ceil(3);
    reader.check_identity()?;
    Ok(answer)
}

enum FileScan {
    Complete,
    InvalidText,
    Limited,
}

fn scan_file<R: ReadAt>(
    reader: &ArchiveReader<R>,
    file: &FileRecord,
    needle: &str,
    limit: usize,
    budget: &mut ScanBudget,
    hits: &mut Vec<u64>,
) -> Result<FileScan> {
    let mut offset = 0u64;
    let mut incomplete = Vec::<u8>::new();
    let mut overlap = String::new();
    while offset < file.size {
        if Instant::now() >= budget.deadline || budget.bytes >= budget.max_bytes {
            return Ok(FileScan::Limited);
        }
        let length = (file.size - offset)
            .min(READ_WINDOW as u64)
            .min(budget.max_bytes - budget.bytes);
        let charge = reader.range_decode_bound(&file.path, offset, length)?;
        if charge > MAX_DECODE_WORK - budget.decode_work {
            return Ok(FileScan::Limited);
        }
        budget.bytes += length;
        budget.decode_work += charge;
        let confirmed_end = offset - incomplete.len() as u64;
        let bytes = reader.read_range(&file.path, offset, length)?;
        offset += length;
        incomplete.extend_from_slice(&bytes);
        let valid = match std::str::from_utf8(&incomplete) {
            Ok(text) => text,
            Err(e) if e.error_len().is_none() && offset < file.size => {
                std::str::from_utf8(&incomplete[..e.valid_up_to()]).expect("validated prefix")
            }
            Err(_) => return Ok(FileScan::InvalidText),
        };
        if crate::access::has_binary_control(valid) {
            return Ok(FileScan::InvalidText);
        }
        let start = confirmed_end - overlap.len() as u64;
        overlap.push_str(valid);
        let mut cursor = 0;
        while hits.len() < limit {
            let Some(rel) = overlap[cursor..].find(needle) else {
                break;
            };
            let found = cursor + rel;
            // Before this window, overlap contained strictly fewer bytes than needle.
            hits.push(start + found as u64);
            cursor = found
                + needle
                    .chars()
                    .next()
                    .expect("validated nonempty query")
                    .len_utf8();
        }
        let keep = overlap.ceil_char_boundary(overlap.len().saturating_sub(needle.len() - 1));
        overlap.drain(..keep);
        let consumed = valid.len();
        incomplete.drain(..consumed);
    }
    Ok(FileScan::Complete)
}
