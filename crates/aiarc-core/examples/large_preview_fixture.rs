//! Build an 8 GiB sparse Basic fixture for local Quick Look checks, then verify every byte.
use aiarc_core::{ArchiveReader, LocalFile, ReadAt, Result};
use aiarc_format::{
    ChunkRecord, Error, FileRecord, Metadata, Section, encode_directory, encode_footer,
    encode_header, encode_metadata,
};
use std::io::{Seek, SeekFrom, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering::Relaxed};
use std::time::Instant;

const CHUNK: usize = 1 << 20;
// Distinct lengths allow the entire DATA section to be a single sparse extent
// while satisfying the format's unique (digest,length) constraint.
const COUNT: u64 = 8225;
const LOGICAL: u64 = 8 << 30;

struct Measured {
    file: LocalFile,
    bytes: AtomicU64,
    calls: AtomicU64,
    data_bytes: AtomicU64,
}

impl ReadAt for &Measured {
    fn len(&self) -> Result<u64> {
        self.file.len()
    }
    fn check_identity(&self) -> Result<()> {
        self.file.check_identity()
    }
    fn read_exact_at(&self, off: u64, buf: &mut [u8]) -> Result<()> {
        self.file.read_exact_at(off, buf)?;
        let n = buf.len() as u64;
        self.bytes.fetch_add(n, Relaxed);
        self.calls.fetch_add(1, Relaxed);
        self.data_bytes.fetch_add(
            (off + n).min(64 + LOGICAL).saturating_sub(off.max(64)),
            Relaxed,
        );
        Ok(())
    }
}

fn main() -> Result<()> {
    let path = PathBuf::from(
        std::env::args_os()
            .nth(1)
            .ok_or(Error::Policy("provide a new archive path"))?,
    );
    let parent = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(std::path::Path::new("."));
    let mut staged = tempfile::NamedTempFile::new_in(parent)?;
    staged.write_all(&encode_header())?;
    let mut chunks = Vec::with_capacity(COUNT as usize);
    let mut whole = blake3::Hasher::new();
    let zeros = vec![0u8; CHUNK];
    let base_sum = LOGICAL - COUNT * (COUNT - 1) / 2;
    let (smallest, extra) = (base_sum / COUNT, base_sum % COUNT);
    let mut offset = 64;
    for i in 0..COUNT {
        let size = smallest + i + u64::from(i >= COUNT - extra);
        let data = &zeros[..size as usize];
        whole.update(data);
        chunks.push(ChunkRecord {
            id: i + 1,
            digest: *blake3::hash(data).as_bytes(),
            raw_len: size as u32,
            stored_offset: offset,
            stored_len: size as u32,
            codec_id: 0,
        });
        offset += size;
    }
    assert_eq!(offset, 64 + LOGICAL);
    let digest = whole.finalize();
    let record = FileRecord {
        id: 1,
        path: "sparse-8GiB.bin".to_owned(),
        kind: 0,
        size: LOGICAL,
        mode: Some(0o600),
        mtime_sec: None,
        mtime_nsec: None,
        content_digest: Some(*digest.as_bytes()),
        chunk_ids: (1..=COUNT).collect(),
    };
    let metadata = encode_metadata(&Metadata {
        files: vec![record],
        chunks,
    })?;
    let data_end = 64 + LOGICAL;
    staged.seek(SeekFrom::Start(data_end))?;
    staged.write_all(&metadata)?;
    let directory = encode_directory(&[
        Section {
            type_id: 1,
            flags: 3,
            offset: 64,
            length: LOGICAL,
            stored_digest: [0; 32],
        },
        Section {
            type_id: 2,
            flags: 1,
            offset: data_end,
            length: metadata.len() as u64,
            stored_digest: *blake3::hash(&metadata).as_bytes(),
        },
    ])?;
    let footer = encode_footer(data_end + metadata.len() as u64, &directory)?;
    staged.write_all(&directory)?;
    staged.write_all(&footer)?;
    staged.flush()?;
    staged.as_file().sync_all()?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let allocated = staged.as_file().metadata()?.blocks() * 512;
        println!("allocated_bytes={allocated}");
        if allocated > 8 << 20 {
            return Err(Error::Limit(
                "fixture filesystem did not preserve sparseness",
            ));
        }
    }
    let source = Measured {
        file: LocalFile::open(staged.path())?,
        bytes: AtomicU64::new(0),
        calls: AtomicU64::new(0),
        data_bytes: AtomicU64::new(0),
    };
    let start = Instant::now();
    let reader = ArchiveReader::open(&source)?;
    let info = reader.inspect()?;
    assert_eq!(reader.list(None, None, 100)?.entries.len(), 1);
    assert!(reader.representative_preview()?.is_none());
    let header_ms = start.elapsed().as_secs_f64() * 1000.0;
    let content = source.data_bytes.load(Relaxed);
    assert_eq!(content, 0);
    println!(
        "archive_bytes={} logical_bytes={LOGICAL} raw_chunks={COUNT} metadata_bytes={} file_blake3={digest}",
        info.archive_size, info.metadata_size
    );
    println!(
        "open_list_repr_ms={header_ms:.3} read_calls={} bytes_read={} data_bytes_read={content}",
        source.calls.load(Relaxed),
        source.bytes.load(Relaxed)
    );
    let start = Instant::now();
    reader.verify_full()?;
    assert_eq!(source.data_bytes.load(Relaxed), LOGICAL);
    println!(
        "verify_full=passed full_seconds={:.3} data_bytes_read={LOGICAL}",
        start.elapsed().as_secs_f64()
    );
    drop(reader);
    drop(source);
    staged
        .persist_noclobber(path)
        .map_err(|e| Error::Io(e.error))?;
    Ok(())
}
