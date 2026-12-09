//! Optional Preview 1 index. Offsets are relative to the separate payload section.
use crate::{Error, FileRecord, Result};

pub const PREVIEW_INDEX: u32 = 0x100;
pub const PREVIEW_PAYLOAD: u32 = 0x101;
pub const MAX_PREVIEWS: usize = 128;
pub const MAX_PREVIEW_BYTES: usize = 128 << 10;
pub const MAX_PREVIEW_PAYLOAD: usize = 4 << 20;
pub const MAX_EXCERPT: usize = 4096;
pub const MAX_THUMB_EDGE: u32 = 128;
const MAGIC: &[u8; 8] = b"IAPR0001";
const ROW: usize = 112;
pub const MAX_PREVIEW_INDEX: usize = 16 + MAX_PREVIEWS * ROW;

#[repr(u8)]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum PreviewKind {
    Attributes,
    Text,
    Thumbnail,
}
#[repr(u8)]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum PreviewStatus {
    Ready,
    Unsupported,
    Error,
    Stale,
}

#[derive(Clone, Debug)]
pub struct PreviewEntry {
    pub file_id: u64,
    pub source_digest: [u8; 32],
    pub kind: PreviewKind,
    pub status: PreviewStatus,
    pub width: u32,
    pub height: u32,
    pub prefix_bytes: u32,
    pub offset: u32,
    pub length: u32,
    pub digest: [u8; 32],
}

pub fn encode_preview_index(entries: &[PreviewEntry]) -> Vec<u8> {
    let mut bytes = Vec::with_capacity(16 + ROW * entries.len());
    bytes.extend(MAGIC);
    bytes.extend((entries.len() as u32).to_le_bytes());
    bytes.extend((ROW as u32).to_le_bytes());
    for p in entries {
        bytes.extend(p.file_id.to_le_bytes());
        bytes.extend(p.source_digest);
        // The three current media types have the same numeric codes as their kind.
        bytes.extend([p.status as u8, p.kind as u8, p.kind as u8, 1, 1, 0, 0, 0]);
        for n in [p.width, p.height, p.prefix_bytes, p.offset, p.length] {
            bytes.extend(n.to_le_bytes());
        }
        bytes.extend(p.digest);
        bytes.extend([0; 12]);
    }
    bytes
}

pub fn parse_preview_index(
    bytes: &[u8],
    files: &[FileRecord],
    payload_len: u64,
) -> Result<Vec<PreviewEntry>> {
    if bytes.len() < 16 || bytes.get(..8) != Some(MAGIC) {
        return Err(Error::Invalid("preview index header"));
    }
    let u32at = |b: &[u8], i: usize| u32::from_le_bytes(b[i..i + 4].try_into().unwrap());
    let count = u32at(bytes, 8) as usize;
    if count > MAX_PREVIEWS || payload_len > MAX_PREVIEW_PAYLOAD as u64 {
        return Err(Error::Limit("preview index or payload budget"));
    }
    if u32at(bytes, 12) != ROW as u32 || bytes.len() != 16 + ROW * count {
        return Err(Error::Invalid("preview index length"));
    }
    let mut entries = Vec::with_capacity(count);
    let mut last_id = 0;
    let mut next = 0u32;
    for row in bytes[16..].as_chunks::<ROW>().0 {
        let id = u64::from_le_bytes(row[..8].try_into().unwrap());
        if id <= last_id || id > files.len() as u64 || files[id as usize - 1].kind != 0 {
            return Err(Error::Invalid("preview file ID"));
        }
        last_id = id;
        if row[42] != row[41] || row[43..48] != [1, 1, 0, 0, 0] || row[100..] != [0; 12] {
            return Err(Error::Unsupported(
                "preview media type, generator, or reserved fields",
            ));
        }
        let kind = match row[41] {
            0 => PreviewKind::Attributes,
            1 => PreviewKind::Text,
            2 => PreviewKind::Thumbnail,
            _ => return Err(Error::Unsupported("preview kind")),
        };
        let status = match row[40] {
            0 => PreviewStatus::Ready,
            1 => PreviewStatus::Unsupported,
            2 => PreviewStatus::Error,
            3 => PreviewStatus::Stale,
            _ => return Err(Error::Unsupported("preview status")),
        };
        let p = PreviewEntry {
            file_id: id,
            source_digest: row[8..40].try_into().unwrap(),
            kind,
            status,
            width: u32at(row, 48),
            height: u32at(row, 52),
            prefix_bytes: u32at(row, 56),
            offset: u32at(row, 60),
            length: u32at(row, 64),
            digest: row[68..100].try_into().unwrap(),
        };
        let shaped = match (kind, status) {
            (PreviewKind::Attributes, s) if s != PreviewStatus::Ready => {
                p.width == 0
                    && p.height == 0
                    && p.prefix_bytes == 0
                    && p.length == 0
                    && p.digest == [0; 32]
            }
            (PreviewKind::Text, PreviewStatus::Ready) => {
                p.width == 0
                    && p.height == 0
                    && p.length == p.prefix_bytes
                    && p.length <= MAX_EXCERPT as u32
                    && (files[id as usize - 1].content_digest != Some(p.source_digest)
                        || u64::from(p.prefix_bytes) <= files[id as usize - 1].size)
            }
            (PreviewKind::Thumbnail, PreviewStatus::Ready) => {
                (1..=MAX_THUMB_EDGE).contains(&p.width)
                    && (1..=MAX_THUMB_EDGE).contains(&p.height)
                    && p.prefix_bytes == 0
                    && p.length > 0
            }
            _ => false,
        };
        if !shaped || p.offset != next || p.length as usize > MAX_PREVIEW_BYTES {
            return Err(Error::Invalid("preview record shape or range"));
        }
        next = next
            .checked_add(p.length)
            .filter(|v| u64::from(*v) <= payload_len)
            .ok_or(Error::Invalid("preview payload extent"))?;
        entries.push(p);
    }
    if u64::from(next) != payload_len {
        return Err(Error::Invalid("preview payload coverage"));
    }
    Ok(entries)
}
