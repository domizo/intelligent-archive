use aiarc_format::{Error, PreviewEntry, PreviewKind, PreviewStatus, Result};
use std::io::Cursor;

#[cfg(any(unix, windows))]
mod writer;
#[cfg(any(unix, windows))]
pub(crate) use writer::PreviewBuilder;

/// Bounded display data. File metadata comes from the canonical FileRecord.
#[derive(Clone, Debug)]
pub struct Preview {
    pub file_id: u64,
    pub source_digest: [u8; 32],
    pub preview_kind: &'static str,
    pub mime_type: &'static str,
    pub width: Option<u32>,
    pub height: Option<u32>,
    pub locator: Option<String>,
    pub generator_id: &'static str,
    pub generator_version: &'static str,
    pub status: &'static str,
    pub payload_digest: Option<[u8; 32]>,
    pub payload: Vec<u8>,
}

impl Preview {
    pub(crate) fn from_entry(e: &PreviewEntry, stale: bool, payload: Vec<u8>) -> Self {
        let (kind, mime) = match e.kind {
            PreviewKind::Attributes => ("attributes", "application/octet-stream"),
            PreviewKind::Text => ("text_excerpt", "text/plain"),
            PreviewKind::Thumbnail => ("thumbnail", "image/png"),
        };
        let status = if stale {
            PreviewStatus::Stale
        } else {
            e.status
        };
        Self {
            file_id: e.file_id,
            source_digest: e.source_digest,
            preview_kind: kind,
            mime_type: mime,
            width: (e.width > 0).then_some(e.width),
            height: (e.height > 0).then_some(e.height),
            locator: (e.kind == PreviewKind::Text).then(|| format!("bytes 0..{}", e.prefix_bytes)),
            generator_id: "aiarc-core",
            generator_version: "1",
            payload,
            payload_digest: (status == PreviewStatus::Ready).then_some(e.digest),
            status: match status {
                PreviewStatus::Ready => "ready",
                PreviewStatus::Unsupported => "unsupported",
                PreviewStatus::Error => "error",
                PreviewStatus::Stale => "stale",
            },
        }
    }
}

fn safe_text(bytes: &[u8]) -> bool {
    std::str::from_utf8(bytes).is_ok_and(|s| s.chars().all(|c| {
        (!c.is_control() || matches!(c, '\n' | '\r' | '\t'))
            && !matches!(c, '\u{061c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
    }))
}

/// The display PNG profile only admits pixel data. In particular the OS renderer never
/// receives animation frames, profiles, textual metadata or compressed ancillary chunks.
fn validate_png(data: &[u8], width: u32, height: u32) -> Result<()> {
    let invalid = || Error::Invalid("thumbnail PNG profile");
    if !data.starts_with(b"\x89PNG\r\n\x1a\n") {
        return Err(invalid());
    }
    let mut rest = &data[8..];
    let mut chunks = 0;
    let mut has_pixels = false;
    while rest.len() >= 12 {
        let n = u32::from_be_bytes(rest[..4].try_into().unwrap()) as usize;
        let (chunk, tail) = rest
            .split_at_checked(n.checked_add(12).ok_or_else(invalid)?)
            .ok_or_else(invalid)?;
        match &chunk[4..8] {
            b"IHDR"
                if chunks == 0
                    && n == 13
                    && chunk[8..12] == width.to_be_bytes()
                    && chunk[12..16] == height.to_be_bytes()
                    && chunk[16..21] == [8, 6, 0, 0, 0] => {}
            b"IDAT" if chunks > 0 => has_pixels = true,
            b"IEND" if has_pixels && n == 0 && tail.is_empty() => {
                let mut decoder = png::Decoder::new(Cursor::new(data));
                decoder.set_limits(png::Limits { bytes: 1 << 20 });
                let mut reader = decoder.read_info().map_err(|_| invalid())?;
                let output_len = (width * height * 4) as usize;
                if reader.output_buffer_size() != Some(output_len) {
                    return Err(invalid());
                }
                reader
                    .next_frame(&mut vec![0; output_len])
                    .map_err(|_| invalid())?;
                return Ok(());
            }
            _ => return Err(invalid()),
        }
        rest = tail;
        chunks += 1;
    }
    Err(invalid())
}

pub(crate) fn validate_payload(e: &PreviewEntry, data: &[u8]) -> Result<()> {
    if blake3::hash(data).as_bytes() != &e.digest {
        return Err(Error::Invalid("preview payload digest"));
    }
    match e.kind {
        PreviewKind::Thumbnail => validate_png(data, e.width, e.height),
        PreviewKind::Text if safe_text(data) => Ok(()),
        _ => Err(Error::Invalid("preview text or media kind")),
    }
}
