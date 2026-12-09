//! WebAssembly adapter for the existing read-only archive API.
#![forbid(unsafe_code)]

use aiarc_core::{ArchiveReader, Error, Inspection, ReadAt, ReadLimits, Result};
use js_sys::Uint8Array;
use serde::Serialize;
use std::cell::RefCell;
use std::io;
use std::ops::Range;
use wasm_bindgen::prelude::*;
use web_sys::{Blob, FileReaderSync};

const METADATA_BYTES: u64 = 8 << 20;
const METADATA_WORKING_BYTES: usize = 64 << 20;
const RANGE_BYTES: usize = 1 << 20;
const CACHE_BYTES: usize = 8 << 20;
const FULL_ARCHIVE_BYTES: u64 = 64 << 20;
const FULL_LOGICAL_BYTES: u64 = 256 << 20;

#[derive(Default, Serialize)]
#[serde(rename_all = "camelCase")]
struct Io {
    reads: u64,
    bytes: u64,
    data_bytes: u64,
}

struct WorkerFile {
    blob: Blob,
    file_reader: FileReaderSync,
    io: Io,
    data_range: Option<Range<u64>>,
    open_reads: Vec<Range<u64>>,
}

impl WorkerFile {
    fn record(&mut self, read: Range<u64>) {
        self.io.reads += 1;
        self.io.bytes += read.end - read.start;
        if let Some(data) = &self.data_range {
            self.io.data_bytes += intersection(data, &read);
        } else {
            // Core's opening sequence reads only a fixed set of envelope and index sections.
            self.open_reads.push(read);
        }
    }
}

fn intersection(a: &Range<u64>, b: &Range<u64>) -> u64 {
    a.end.min(b.end).saturating_sub(a.start.max(b.start))
}

thread_local! {
    // Each dedicated Worker owns one archive. JS-backed values never leave their thread.
    static FILE: RefCell<Option<WorkerFile>> = const { RefCell::new(None) };
}

struct BlobSource {
    size: u64,
}

impl BlobSource {
    fn open(blob: Blob, max_bytes: u64) -> Result<Self> {
        let size = blob.size();
        if !(0.0..=max_bytes as f64).contains(&size) || size.fract() != 0.0 {
            return Err(Error::Limit("archive size"));
        }
        FILE.with_borrow_mut(|file| {
            if file.is_some() {
                return Err(Error::Policy("the worker already has an open archive"));
            }
            let file_reader = FileReaderSync::new().map_err(|_| {
                Error::Unsupported("synchronous file reading requires a dedicated browser worker")
            })?;
            *file = Some(WorkerFile {
                blob,
                file_reader,
                io: Io::default(),
                data_range: None,
                open_reads: Vec::new(),
            });
            Ok(Self { size: size as u64 })
        })
    }
}

impl Drop for BlobSource {
    fn drop(&mut self) {
        FILE.with_borrow_mut(|file| *file = None);
    }
}

impl ReadAt for BlobSource {
    fn len(&self) -> Result<u64> {
        Ok(self.size)
    }

    fn read_exact_at(&self, offset: u64, out: &mut [u8]) -> Result<()> {
        let end = offset
            .checked_add(out.len() as u64)
            .filter(|&end| end <= self.size)
            .ok_or(Error::Invalid("read outside the browser file"))?;
        FILE.with_borrow_mut(|file| {
            let file = file
                .as_mut()
                .ok_or(Error::Policy("browser file unavailable"))?;
            let slice = file
                .blob
                .slice_with_f64_and_f64(offset as f64, end as f64)
                .map_err(|_| io::Error::other("browser file slice failed"))?;
            let buffer = file
                .file_reader
                .read_as_array_buffer(&slice)
                .map_err(|_| io::Error::other("browser file read failed"))?;
            file.record(offset..end);
            let bytes = Uint8Array::new(&buffer);
            if bytes.length() as usize != out.len() {
                return Err(Error::Invalid("short browser file read"));
            }
            bytes.copy_to(out);
            Ok(())
        })
    }
}

fn js_error(error: impl ToString) -> JsError {
    JsError::new(&error.to_string())
}

fn json(value: &impl Serialize) -> std::result::Result<String, JsError> {
    serde_json::to_string(value).map_err(js_error)
}

#[wasm_bindgen]
pub struct BrowserArchive {
    reader: ArchiveReader<BlobSource>,
    inspection: Inspection,
}

#[wasm_bindgen]
impl BrowserArchive {
    #[wasm_bindgen(constructor)]
    pub fn open(blob: Blob) -> std::result::Result<BrowserArchive, JsError> {
        let limits = ReadLimits {
            metadata_bytes: METADATA_BYTES,
            range_bytes: RANGE_BYTES,
            cache_bytes: CACHE_BYTES,
            ..ReadLimits::default()
        };
        let source = BlobSource::open(blob, limits.archive_bytes).map_err(js_error)?;
        let reader = ArchiveReader::open_with_memory_limit(source, limits, METADATA_WORKING_BYTES)
            .map_err(js_error)?;
        let inspection = reader.inspect().map_err(js_error)?;
        let data = reader.data_range();
        FILE.with_borrow_mut(|file| {
            if let Some(file) = file {
                file.io.data_bytes = file
                    .open_reads
                    .drain(..)
                    .map(|r| intersection(&data, &r))
                    .sum();
                file.data_range = Some(data);
            }
        });
        Ok(Self { reader, inspection })
    }

    pub fn inspect(&self) -> std::result::Result<String, JsError> {
        json(&self.inspection)
    }

    pub fn list(
        &self,
        prefix: Option<String>,
        after: Option<String>,
        limit: usize,
    ) -> std::result::Result<String, JsError> {
        if limit > 100 {
            return Err(js_error(Error::Limit("browser list page size")));
        }
        json(
            &self
                .reader
                .list(prefix.as_deref(), after.as_deref(), limit)
                .map_err(js_error)?,
        )
    }

    pub fn read_range(
        &self,
        path: &str,
        offset: u64,
        length: u64,
    ) -> std::result::Result<Vec<u8>, JsError> {
        self.reader
            .read_range(path, offset, length)
            .map_err(js_error)
    }

    pub fn verify(&self, full: bool) -> std::result::Result<(), JsError> {
        if !full {
            return self.reader.check_identity().map_err(js_error);
        }
        if self.inspection.archive_size > FULL_ARCHIVE_BYTES
            || self.inspection.logical_size > FULL_LOGICAL_BYTES
        {
            return Err(js_error(Error::Limit(
                "browser full verification permits up to 64 MiB stored and 256 MiB logical",
            )));
        }
        self.reader.verify_full().map_err(js_error)
    }

    pub fn take_io(&self) -> std::result::Result<String, JsError> {
        FILE.with_borrow_mut(|file| {
            let file = file
                .as_mut()
                .ok_or_else(|| js_error("browser file unavailable"))?;
            json(&std::mem::take(&mut file.io))
        })
    }
}
