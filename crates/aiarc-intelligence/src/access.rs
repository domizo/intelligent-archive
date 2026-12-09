//! Direct AI access to Basic 0.1 and its compatible profiles. The same
//! ArchiveReader supplies manifest facts and integrity-checked byte ranges.
use crate::{SearchIndex, file_category, vector::LocalModel};
use aiarc_core::{ArchiveReader, Error, FileRecord, ReadAt, Result};
use serde_json::{Value, json};
use std::path::Path;

pub const MAX_TEXT_BYTES: usize = 64 << 10;

pub(crate) fn has_binary_control(text: &str) -> bool {
    text.bytes()
        .any(|b| b.is_ascii_control() && !matches!(b, b'\n' | b'\r' | b'\t'))
}

/// Resolve one archive-relative selector, independent of the host filesystem.
pub fn resolve<'a, R: ReadAt>(
    reader: &'a ArchiveReader<R>,
    file_id: Option<u64>,
    path: Option<&str>,
) -> Result<&'a FileRecord> {
    match (file_id, path) {
        (Some(id), None) => {
            reader.check_identity()?;
            usize::try_from(id)
                .ok()
                .and_then(|n| n.checked_sub(1))
                .and_then(|n| reader.files().get(n))
                .ok_or(Error::Policy("unknown file ID"))
        }
        (None, Some(path)) => reader.stat(path),
        _ => Err(Error::Policy(
            "supply exactly one file_id or archive-relative path",
        )),
    }
}

/// Existing MCP metadata shape. A file category is inferred from the name.
pub fn metadata(f: &FileRecord) -> Value {
    let extension = (f.kind == 0)
        .then(|| Path::new(&f.path).extension().and_then(|s| s.to_str()))
        .flatten();
    let mtime = f.mtime_sec.map(|s| {
        if s.unsigned_abs() > (1 << 53) - 1 {
            json!(s.to_string())
        } else {
            json!(s)
        }
    });
    json!({
        "file_id":f.id, "path":f.path, "kind":if f.kind == 0 {"file"} else {"directory"},
        "format_category":file_category(f), "category_source":"filename",
        "extension":extension, "tags":null, "tags_state":"not_stored",
        "size":f.size, "mode":f.mode, "mtime_sec":mtime,"mtime_nsec":f.mtime_nsec,
        "source_digest":f.content_digest.map(|d| blake3::Hash::from_bytes(d).to_hex().to_string()),
        "is_derived":false
    })
}

/// L0 is made entirely from verified directory/manifest information and the
/// state of the already-open search backend. It never opens an optional index.
pub fn bootstrap<R: ReadAt>(
    reader: &ArchiveReader<R>,
    archive_id: &str,
    index: &SearchIndex,
    model: Option<&LocalModel>,
) -> Result<Value> {
    if archive_id.is_empty()
        || archive_id.len() > 128
        || !archive_id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
    {
        return Err(Error::Policy("invalid archive ID"));
    }
    index.check_reader(reader)?;
    let info = reader.inspect()?;
    let mut entrypoints = Vec::new();
    for name in [
        "README.md",
        "README",
        "README.txt",
        "readme.md",
        "docs/README.md",
        "DEVELOPMENT_SPEC.md",
        "docs/architecture.md",
        "AGENTS.md",
    ] {
        if let Ok(i) = reader
            .files()
            .binary_search_by(|f| f.path.as_str().cmp(name))
            && reader.files()[i].kind == 0
        {
            entrypoints.push(name);
        }
    }
    reader.check_identity()?;
    Ok(json!({
        "schema_version":1, "archive_id":archive_id,
        "archive_identity":{"format_version":info.format_version, "generation":1,
            "metadata_digest":blake3::Hash::from_bytes(reader.metadata_digest()).to_hex().as_str(),
            "directory_digest":blake3::Hash::from_bytes(reader.directory_digest()).to_hex().as_str()},
        "profile":info.profile.to_ascii_lowercase(), "file_count":index.coverage.total_files,
        "entry_count":info.entry_count, "logical_size_bytes":info.logical_size,
        "capabilities":{"list":true,"metadata_search":true,"literal_search":true,"read_range":true,
            "read_text":true,"fulltext_search":index.status == "ready",
            "semantic_search":index.vectors.as_ref().zip(model)
                .is_some_and(|(v,m)| v.indexed_rows() != 0 && v.info() == m.info()),
            "preview":info.has_preview, "relationships":false},
        "index_status":index.status,"context_entrypoints":entrypoints,"summary":null,
        "trust":"untrusted_archive_data"
    }))
}

/// L4 as an original UTF-8 byte window. Validate only the requested content,
/// preserve its exact bytes (including BOM and CRLF), and never emit U+FFFD.
pub fn read_text<R: ReadAt>(
    reader: &ArchiveReader<R>,
    path: &str,
    offset: u64,
    max_bytes: usize,
) -> Result<Value> {
    if !(1..=MAX_TEXT_BYTES).contains(&max_bytes) {
        return Err(Error::Limit("text byte limit"));
    }
    let file = reader.stat(path)?;
    let remaining = file
        .size
        .checked_sub(offset)
        .ok_or(Error::Policy("range outside file"))?;
    let bytes = reader.read_range(path, offset, remaining.min(max_bytes as u64))?;
    let text = match std::str::from_utf8(&bytes) {
        Ok(text) => text,
        Err(error) if error.error_len().is_none() && (bytes.len() as u64) < remaining => {
            if error.valid_up_to() == 0 {
                return Err(Error::Limit("text byte limit too small for next character"));
            }
            std::str::from_utf8(&bytes[..error.valid_up_to()]).expect("validated UTF-8 prefix")
        }
        Err(_) => return Err(Error::Policy("invalid UTF-8 text or start boundary")),
    };
    if has_binary_control(text) {
        return Err(Error::Policy("binary control byte in text range"));
    }
    let end = offset + text.len() as u64;
    let digest = file.content_digest.expect("regular file has a digest");
    Ok(json!({
        "schema_version":1,"generation":1,"file_id":file.id,"path":file.path,
        "source_digest":blake3::Hash::from_bytes(digest).to_hex().as_str(),
        "locator":{"type":"byte_range","start":offset,"end":end},
        "is_derived":false,"trust":"untrusted_archive_data",
        "integrity":{"status": if bytes.is_empty() {"structure_verified"} else {"chunks_verified"},
            "file_verified":false},
        "truncated":offset != 0 || end < file.size,"next_offset":(end < file.size).then_some(end),
        "text":text
    }))
}
