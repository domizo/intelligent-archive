//! Bounded, opt-in derived context. The Basic reader does not depend on this crate.
pub mod access;
mod database;
pub mod direct_search;
pub mod exchange;
mod extract;
mod search;
pub mod vector;

use aiarc_core::{ArchiveReader, Error, FileRecord, ReadAt, Result};
pub use extract::file_category;
pub use search::{Filters, SearchMode, SearchRequest, SearchResponse};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use vector::{LocalModel, VectorIndex};

pub const MAX_DOCUMENTS: usize = 8192;
pub const MAX_FILE_BYTES: usize = 256 << 10;
pub const MAX_TEXT_BYTES: usize = 4 << 20;
pub const MAX_SEGMENTS: usize = 8192;
pub const SEGMENT_BYTES: usize = 2048;
pub const OVERLAP_BYTES: usize = 256;
pub const GENERATION: &str = "aiarc-context/1;utf8/1;lines=2048B;overlap=256B;unicode61+trigram/1";

#[derive(Default, Debug)]
pub struct IndexOptions {
    pub paths: Vec<String>,
    pub all: bool,
    pub summaries: bool,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Coverage {
    /// Only total_files is authoritative when the section could not be loaded.
    pub known: bool,
    pub total_files: usize,
    pub selected: usize,
    pub indexed: usize,
    pub unsupported: usize,
    pub failed: usize,
    pub limited: usize,
    pub excluded: usize,
    pub segments: usize,
    pub vector_rows: usize,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Locator {
    #[serde(rename = "type")]
    pub kind: String,
    pub start: u64,
    pub end: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ExtractorInfo {
    pub id: String,
    pub version: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Evidence {
    pub file_id: u64,
    pub path: String,
    pub source_digest: String,
    pub segment_id: Option<String>,
    pub locator: Option<Locator>,
    pub extractor: Option<ExtractorInfo>,
    pub model: Option<serde_json::Value>,
    pub is_derived: bool,
    pub truncated: bool,
    pub text: String,
}

fn file_evidence(file: &FileRecord) -> Evidence {
    Evidence {
        file_id: file.id,
        path: file.path.clone(),
        source_digest: file
            .content_digest
            .map_or_else(String::new, |v| blake3::Hash::from(v).to_hex().to_string()),
        segment_id: None,
        locator: None,
        extractor: None,
        model: None,
        is_derived: false,
        truncated: false,
        text: String::new(),
    }
}

struct Document {
    file_id: u64,
    digest: [u8; 32],
    status: String,
    body: Option<String>,
    summary: Option<String>,
}

pub struct SearchIndex {
    pub vector_status: String,
    pub status: String,
    pub coverage: Coverage,
    generation: [u8; 32],
    directory_digest: [u8; 32],
    docs: BTreeMap<u64, Document>,
    segments: Vec<Evidence>,
    db: Option<std::cell::RefCell<rusqlite::Connection>>,
    vectors: Option<VectorIndex>,
}

pub fn build_index<R: ReadAt>(
    reader: &ArchiveReader<R>,
    options: &IndexOptions,
) -> Result<(Vec<u8>, Coverage)> {
    build_index_with_model(reader, options, None)
}

pub fn build_index_with_model<R: ReadAt>(
    reader: &ArchiveReader<R>,
    options: &IndexOptions,
    model: Option<&LocalModel>,
) -> Result<(Vec<u8>, Coverage)> {
    let docs = extract::extract(reader, options)?;
    let segments = extract::segments(reader, &docs)?;
    let vectors = model
        .map(|m| VectorIndex::build(m, &segments))
        .transpose()?;
    let counts = coverage(reader, &docs, segments.len(), vectors.as_ref());
    let bytes = database::encode(reader.metadata_digest(), &docs, &segments, vectors.as_ref())?;
    reader.check_identity()?;
    Ok((bytes, counts))
}

fn coverage<R: ReadAt>(
    reader: &ArchiveReader<R>,
    docs: &BTreeMap<u64, Document>,
    segments: usize,
    vectors: Option<&VectorIndex>,
) -> Coverage {
    let total_files = reader.files().iter().filter(|f| f.kind == 0).count();
    let mut counts = Coverage {
        known: true,
        total_files,
        selected: docs.len(),
        excluded: total_files - docs.len(),
        segments,
        vector_rows: vectors.map_or(0, VectorIndex::indexed_rows),
        ..Coverage::default()
    };
    for d in docs.values() {
        match d.status.as_str() {
            "indexed" => counts.indexed += 1,
            "unsupported" => counts.unsupported += 1,
            "limited" => counts.limited += 1,
            _ => counts.failed += 1,
        }
    }
    counts
}

impl SearchIndex {
    fn check_reader<R: ReadAt>(&self, reader: &ArchiveReader<R>) -> Result<()> {
        reader.check_identity()?;
        if reader.metadata_digest() != self.generation
            || reader.directory_digest() != self.directory_digest
        {
            return Err(Error::Policy(
                "search handle belongs to another archive generation",
            ));
        }
        Ok(())
    }

    fn without_index<R: ReadAt>(reader: &ArchiveReader<R>, status: &str) -> Self {
        let total_files = reader.files().iter().filter(|f| f.kind == 0).count();
        let known = status == "missing";
        Self {
            status: status.into(),
            vector_status: if status == "missing" {
                "missing"
            } else {
                "not_loaded"
            }
            .into(),
            coverage: Coverage {
                known,
                total_files,
                excluded: if known { total_files } else { 0 },
                ..Coverage::default()
            },
            generation: reader.metadata_digest(),
            directory_digest: reader.directory_digest(),
            docs: BTreeMap::new(),
            segments: Vec::new(),
            db: None,
            vectors: None,
        }
    }

    /// Expose L0/L1 using only previously validated Core metadata. No SQLite section I/O.
    pub fn metadata_only<R: ReadAt>(reader: &ArchiveReader<R>) -> Result<Self> {
        let status = if reader.inspect()?.has_intelligence_index {
            "not_loaded"
        } else {
            "missing"
        };
        Ok(Self::without_index(reader, status))
    }

    pub fn load<R: ReadAt>(reader: &ArchiveReader<R>) -> Result<Self> {
        let bytes = reader.read_optional_section(
            aiarc_core::INTELLIGENCE_INDEX,
            aiarc_core::MAX_INTELLIGENCE_INDEX,
        );
        let decoded = bytes.and_then(|bytes| {
            bytes
                .map(|bytes| database::decode(reader, &bytes))
                .transpose()
        });
        reader.check_identity()?;
        match decoded {
            Ok(Some(index)) => Ok(index),
            Err(error @ (Error::Io(_) | Error::Authentication)) => Err(error),
            result => {
                let status = match result {
                    Ok(None) => "missing",
                    Err(Error::Unsupported(_)) => "stale",
                    Err(Error::Limit(_)) => "limited",
                    _ => "corrupt",
                };
                Ok(Self::without_index(reader, status))
            }
        }
    }

    pub fn segments(&self) -> &[Evidence] {
        &self.segments
    }

    pub fn summary(&self, file_id: u64) -> Result<Option<Evidence>> {
        let Some(text) = self.docs.get(&file_id).and_then(|d| d.summary.as_ref()) else {
            return Ok(None);
        };
        let Some(mut e) = self.segments.iter().find(|e| e.file_id == file_id).cloned() else {
            return Ok(None);
        };
        e.text = text.clone();
        e.segment_id = Some(format!("summary-{file_id}"));
        e.extractor = Some(ExtractorInfo {
            id: "extractive-leading-text".into(),
            version: "1".into(),
        });
        e.locator = Some(Locator {
            kind: "byte_range".into(),
            start: 0,
            end: text.len() as u64,
        });
        e.truncated = self.docs[&file_id]
            .body
            .as_ref()
            .is_some_and(|body| body.len() > text.len());
        Ok(Some(e))
    }

    /// Cursors are UTF-8 byte offsets relative to the requested segment (or file).
    pub fn read_text(
        &self,
        file_id: u64,
        segment_id: Option<&str>,
        cursor: usize,
        limit: usize,
    ) -> Result<serde_json::Value> {
        if !(1..=65536).contains(&limit) {
            return Err(Error::Limit("text byte limit"));
        }
        let body = self
            .docs
            .get(&file_id)
            .and_then(|d| d.body.as_deref())
            .ok_or(Error::Unsupported("no extracted text"))?;
        let first = self.segments.partition_point(|e| e.file_id < file_id);
        let base = self
            .segments
            .get(first)
            .filter(|e| e.file_id == file_id)
            .ok_or(Error::Invalid("missing context record"))?;
        let (mut evidence, text, start) = if let Some(id) = segment_id {
            let e = self.segments[first..]
                .iter()
                .take_while(|e| e.file_id == file_id)
                .find(|e| e.segment_id.as_deref() == Some(id))
                .ok_or(Error::Policy("unknown segment ID"))?;
            (
                e.clone(),
                e.text.as_str(),
                e.locator.as_ref().expect("constructed locator").start,
            )
        } else {
            (base.clone(), body, 0)
        };
        if cursor > text.len() || !text.is_char_boundary(cursor) {
            return Err(Error::Policy("text cursor is not a UTF-8 boundary"));
        }
        let end = text.floor_char_boundary(cursor.saturating_add(limit).min(text.len()));
        if cursor == end && end < text.len() {
            return Err(Error::Limit("text byte limit too small for next character"));
        }
        evidence.text = text[cursor..end].into();
        if segment_id.is_none() {
            evidence.segment_id = None
        }
        evidence.locator = Some(Locator {
            kind: "byte_range".into(),
            start: start + cursor as u64,
            end: start + end as u64,
        });
        evidence.truncated = end < text.len() || cursor != 0;
        Ok(serde_json::json!({"record":evidence,"next_cursor":(end<text.len()).then_some(end)}))
    }
}
