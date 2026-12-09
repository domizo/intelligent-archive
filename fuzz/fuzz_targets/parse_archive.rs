#![no_main]
use aiarc_core::{ArchiveReader, MemorySource, ReadLimits, codec::decode_chunk};
use aiarc_format::{ChunkRecord, Footer, Section};
use libfuzzer_sys::fuzz_target;

fuzz_target!(|bytes: &[u8]| {
    if bytes.len() > 1 << 18 {
        return;
    }
    let digest = *blake3::hash(bytes).as_bytes();
    let size = bytes.len() as u64;
    let _ = aiarc_format::parse_header(bytes);
    let footer = Footer {
        dir_offset: 64 + size,
        dir_len: size,
        dir_digest: digest,
    };
    let _ = aiarc_format::parse_directory(bytes, &footer);
    let data = Section {
        type_id: 1,
        flags: 3,
        offset: 64,
        length: size,
        stored_digest: [0; 32],
    };
    let meta = Section {
        type_id: 2,
        flags: 1,
        offset: 64 + size,
        length: size,
        stored_digest: digest,
    };
    let _ = aiarc_format::parse_metadata(bytes, &data, &meta);
    if let Ok(s) = std::str::from_utf8(bytes) {
        let _ = aiarc_format::validate_path(s);
    }
    if let Some(head) = bytes.get(..4) {
        let payload = &bytes[4..];
        let raw_len = u32::from_le_bytes(head.try_into().unwrap()) % (1 << 20) + 1;
        let c = ChunkRecord {
            id: 1,
            digest,
            codec_id: 1,
            raw_len,
            stored_len: payload.len() as u32,
            stored_offset: 64,
        };
        let _ = decode_chunk(payload, &c);
    }
    if let Some((length, index)) = bytes.split_at_checked(4)
        && index.starts_with(b"IAPR0001")
    {
        let files: Vec<_> = (1..=2)
            .map(|id| aiarc_format::FileRecord {
                id,
                path: id.to_string(),
                kind: 0,
                size: 4096,
                mode: None,
                mtime_sec: None,
                mtime_nsec: None,
                content_digest: Some(digest),
                chunk_ids: Vec::new(),
            })
            .collect();
        let extent = u32::from_le_bytes(length.try_into().unwrap());
        let _ = aiarc_format::parse_preview_index(index, &files, u64::from(extent));
    }
    let limits = ReadLimits {
        metadata_bytes: 1 << 18,
        archive_bytes: 1 << 18,
        range_bytes: 8192,
        cache_bytes: 0,
    };
    if let Ok(r) = ArchiveReader::open_with_limits(MemorySource(bytes.to_vec()), limits) {
        let _ = r.representative_preview();
        for f in r.files().iter().take(8) {
            let _ = r.preview(f.id);
            let _ = r.read_range(&f.path, 0, f.size.min(128));
            let _ = r.read_range(&f.path, f.size, 0);
            let _ = r.read_range(&f.path, u64::MAX, 1);
        }
    }
});
