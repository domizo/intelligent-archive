//! Measure one explicit sidecar build, keeping archive reads separate from open.
use aiarc_core::{ArchiveReader, ChunkRecord, LocalFile, ReadAt, Result};
use aiarc_intelligence::{IndexOptions, direct_search::build_sidecar};
use serde_json::json;
use std::ops::Range;
use std::path::Path;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicU64, Ordering::Relaxed};

struct Source {
    file: LocalFile,
    data: OnceLock<Range<u64>>,
    bytes: AtomicU64,
    data_bytes: AtomicU64,
    raw_bytes: AtomicU64,
    reads: AtomicU64,
}

impl ReadAt for Source {
    fn len(&self) -> Result<u64> {
        self.file.len()
    }
    fn check_identity(&self) -> Result<()> {
        self.file.check_identity()
    }
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        self.file.read_exact_at(offset, buf)?;
        let n = buf.len() as u64;
        self.reads.fetch_add(1, Relaxed);
        self.bytes.fetch_add(n, Relaxed);
        if let Some(data) = self.data.get() {
            let overlap = (offset + n)
                .min(data.end)
                .saturating_sub(offset.max(data.start));
            self.data_bytes.fetch_add(overlap, Relaxed);
        }
        Ok(())
    }
    fn before_chunk(&self, chunk: &ChunkRecord, hit: bool) -> Result<()> {
        if !hit {
            self.raw_bytes.fetch_add(chunk.raw_len.into(), Relaxed);
        }
        Ok(())
    }
}

fn main() -> std::result::Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let [archive, sidecar] = &args[..] else {
        return Err("usage: direct_index_io ARCHIVE NEW_PRIVATE_INDEX_PATH".into());
    };
    let source = Source {
        file: LocalFile::open(Path::new(archive))?,
        data: OnceLock::new(),
        bytes: 0.into(),
        data_bytes: 0.into(),
        raw_bytes: 0.into(),
        reads: 0.into(),
    };
    let reader = ArchiveReader::open(&source)?;
    let open_bytes = source.bytes.swap(0, Relaxed);
    let open_reads = source.reads.swap(0, Relaxed);
    source.data.set(reader.data_range()).unwrap();
    let (size, coverage) = build_sidecar(
        &reader,
        &IndexOptions {
            all: true,
            ..Default::default()
        },
        Path::new(sidecar),
    )?;
    println!(
        "{}",
        json!({
            "sidecar_bytes":size, "coverage":coverage, "open_bytes":open_bytes, "open_reads":open_reads,
            "build_reads":source.reads.load(Relaxed), "build_read_bytes":source.bytes.load(Relaxed),
            "build_original_data_bytes":source.data_bytes.load(Relaxed), "build_raw_bytes":source.raw_bytes.load(Relaxed)
        })
    );
    Ok(())
}
