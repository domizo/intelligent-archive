use super::safe_text;
#[cfg(feature = "image-previews")]
use aiarc_format::MAX_THUMB_EDGE;
use aiarc_format::{
    Error, FileRecord, MAX_EXCERPT, MAX_PREVIEW_BYTES, MAX_PREVIEW_PAYLOAD, MAX_PREVIEWS,
    PreviewEntry, PreviewKind, PreviewStatus, Result,
};
#[cfg(feature = "image-previews")]
use image::{DynamicImage, ImageFormat, ImageReader, Limits};
#[cfg(feature = "image-previews")]
use std::io::Cursor;
use std::path::Path;
use std::time::{Duration, Instant};

const IMAGE_INPUT: usize = 4 << 20;
#[cfg(feature = "image-previews")]
const IMAGE_EDGE: u32 = 2048;
const GENERATION_TIME: Duration = Duration::from_secs(2);

#[derive(Default)]
pub(crate) struct PreviewBuilder {
    pub entries: Vec<PreviewEntry>,
    pub payload: Vec<u8>,
    spent: Duration,
}

fn source_kind(path: &str) -> PreviewKind {
    let ext = Path::new(path)
        .extension()
        .and_then(|e| e.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    match ext.as_str() {
        "png" | "jpg" | "jpeg" => PreviewKind::Thumbnail,
        "txt" | "md" | "csv" | "tsv" | "json" | "jsonl" | "yaml" | "yml" | "toml" | "rs" | "py"
        | "swift" | "c" | "h" | "cpp" | "js" | "ts" | "css" | "html" | "xml" | "log" | "sh"
        | "go" | "java" | "sql" => PreviewKind::Text,
        _ => PreviewKind::Attributes,
    }
}

#[cfg(feature = "image-previews")]
fn decode_image(bytes: &[u8], format: ImageFormat, edge: u32) -> Result<DynamicImage> {
    let mut reader = ImageReader::with_format(Cursor::new(bytes), format);
    let mut limits = Limits::default();
    limits.max_image_width = Some(edge);
    limits.max_image_height = Some(edge);
    limits.max_alloc = Some(48 << 20);
    reader.limits(limits);
    reader.decode().map_err(|e| match e {
        image::ImageError::Limits(_) => Error::Limit("image decoding budget"),
        _ => Error::Invalid("bounded image decoding"),
    })
}

#[cfg(feature = "image-previews")]
fn thumbnail(bytes: &[u8], deadline: Instant) -> Result<(Vec<u8>, u32, u32)> {
    let check_time = || {
        if Instant::now() >= deadline {
            Err(Error::Limit("preview generation time"))
        } else {
            Ok(())
        }
    };
    check_time()?;
    let format = image::guess_format(bytes).map_err(|_| Error::Invalid("image signature"))?;
    if !matches!(format, ImageFormat::Png | ImageFormat::Jpeg) {
        return Err(Error::Unsupported("image format"));
    }
    let image = decode_image(bytes, format, IMAGE_EDGE)?;
    check_time()?;
    let small = if image.width().max(image.height()) > MAX_THUMB_EDGE {
        image.thumbnail(MAX_THUMB_EDGE, MAX_THUMB_EDGE)
    } else {
        image
    };
    check_time()?;
    let (w, h) = (small.width(), small.height());
    let mut encoded = Cursor::new(Vec::new());
    DynamicImage::ImageRgba8(small.into_rgba8())
        .write_to(&mut encoded, ImageFormat::Png)
        .map_err(|_| Error::Invalid("thumbnail encoding"))?;
    check_time()?;
    Ok((encoded.into_inner(), w, h))
}

#[cfg(not(feature = "image-previews"))]
fn thumbnail(_: &[u8], _: Instant) -> Result<(Vec<u8>, u32, u32)> {
    Err(Error::Unsupported(
        "image preview generation was disabled at build time",
    ))
}

impl PreviewBuilder {
    pub fn input_limit(&self, path: &str, size: u64) -> usize {
        if self.entries.len() >= MAX_PREVIEWS || self.spent >= GENERATION_TIME {
            return 0;
        }
        match source_kind(path) {
            PreviewKind::Text => size.min(MAX_EXCERPT as u64) as usize,
            PreviewKind::Thumbnail
                if cfg!(feature = "image-previews") && size <= IMAGE_INPUT as u64 =>
            {
                size as usize
            }
            _ => 0,
        }
    }

    pub fn add(&mut self, f: &FileRecord, bytes: &[u8]) {
        if self.entries.len() >= MAX_PREVIEWS || f.kind != 0 {
            return;
        }
        let start = Instant::now();
        let mut e = PreviewEntry {
            file_id: f.id,
            source_digest: f.content_digest.unwrap(),
            kind: PreviewKind::Attributes,
            status: PreviewStatus::Unsupported,
            offset: self.payload.len() as u32,
            length: 0,
            width: 0,
            height: 0,
            prefix_bytes: 0,
            digest: [0; 32],
        };
        let mut generated = Vec::new();
        if self.spent < GENERATION_TIME {
            match source_kind(&f.path) {
                PreviewKind::Text => {
                    let mut end = bytes.len();
                    if let Err(err) = std::str::from_utf8(bytes)
                        && err.error_len().is_none()
                        && (bytes.len() as u64) < f.size
                    {
                        end = err.valid_up_to();
                    }
                    if safe_text(&bytes[..end]) {
                        generated.extend_from_slice(&bytes[..end]);
                        e.kind = PreviewKind::Text;
                        e.prefix_bytes = end as u32;
                        e.status = PreviewStatus::Ready;
                    } else {
                        e.status = PreviewStatus::Error;
                    }
                }
                PreviewKind::Thumbnail
                    if cfg!(feature = "image-previews") && f.size <= IMAGE_INPUT as u64 =>
                {
                    match thumbnail(bytes, start + (GENERATION_TIME - self.spent)) {
                        Ok((png, w, h)) => {
                            generated = png;
                            e.kind = PreviewKind::Thumbnail;
                            e.width = w;
                            e.height = h;
                            e.status = PreviewStatus::Ready;
                        }
                        Err(Error::Limit(_) | Error::Unsupported(_)) => {}
                        Err(_) => e.status = PreviewStatus::Error,
                    }
                }
                _ => {}
            }
        }
        self.spent += start.elapsed();
        if e.status == PreviewStatus::Ready {
            if self.spent >= GENERATION_TIME
                || generated.len() > MAX_PREVIEW_BYTES
                || self.payload.len() + generated.len() > MAX_PREVIEW_PAYLOAD
            {
                e.kind = PreviewKind::Attributes;
                e.status = PreviewStatus::Unsupported;
                e.width = 0;
                e.height = 0;
                e.prefix_bytes = 0;
            } else {
                e.length = generated.len() as u32;
                e.digest = *blake3::hash(&generated).as_bytes();
                self.payload.extend(generated);
            }
        }
        self.entries.push(e);
    }
}
