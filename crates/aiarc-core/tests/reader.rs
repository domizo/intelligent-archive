use aiarc_core::{
    ArchiveReader, Error, MemorySource, ReadAt, ReadLimits, Result, codec::decode_chunk,
};
use aiarc_format::{ChunkRecord, FileRecord, Metadata, Section};
use proptest::prelude::*;
use std::sync::{Arc, Mutex};

fn record(id: u64, offset: u64, bytes: &[u8], stored: usize, codec_id: u8) -> ChunkRecord {
    ChunkRecord {
        id,
        stored_offset: offset,
        digest: *blake3::hash(bytes).as_bytes(),
        raw_len: bytes.len() as u32,
        stored_len: stored as u32,
        codec_id,
    }
}
fn section(id: u32, offset: u64, bytes: &[u8]) -> Section {
    Section {
        type_id: id,
        offset,
        length: bytes.len() as u64,
        flags: match id {
            1 => 3,
            2 => 1,
            _ => 0,
        },
        stored_digest: if id == 1 {
            [0; 32]
        } else {
            *blake3::hash(bytes).as_bytes()
        },
    }
}
// Three consecutive RAW chunks; file reuses them out of physical order.
fn fixture() -> Vec<u8> {
    let (a, b, c) = (b"first", b"second", b"third");
    let ordered = [c.as_slice(), b, a, b].concat();
    let chunks = vec![
        record(1, 64, a, 5, 0),
        record(2, 69, b, 6, 0),
        record(3, 75, c, 5, 0),
    ];
    let file = FileRecord {
        id: 1,
        path: "entry".into(),
        kind: 0,
        size: ordered.len() as u64,
        mode: None,
        mtime_sec: None,
        mtime_nsec: None,
        content_digest: Some(*blake3::hash(&ordered).as_bytes()),
        chunk_ids: vec![3, 2, 1, 2],
    };
    let meta = aiarc_format::encode_metadata(&Metadata {
        files: vec![file],
        chunks,
    })
    .unwrap();
    let mut wire = aiarc_format::encode_header().to_vec();
    let data = [a.as_slice(), b, c].concat();
    let sections = vec![
        section(1, 64, &data),
        section(2, 80, &meta),
        section(99, 80 + meta.len() as u64, b"X"),
    ];
    wire.extend(data);
    wire.extend(meta);
    wire.push(b'X');
    let dir = aiarc_format::encode_directory(&sections).unwrap();
    let footer = aiarc_format::encode_footer(wire.len() as u64, &dir).unwrap();
    wire.extend(dir);
    wire.extend(footer);
    wire
}
type Reads = Arc<Mutex<Vec<(u64, usize)>>>;
struct Meter {
    bytes: MemorySource,
    reads: Reads,
}
impl ReadAt for Meter {
    fn len(&self) -> Result<u64> {
        self.bytes.len()
    }
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        self.reads.lock().unwrap().push((offset, buf.len()));
        self.bytes.read_exact_at(offset, buf)
    }
}

#[test]
fn listing_reads_no_data_and_range_reads_only_its_distinct_blocks() {
    let reads = Reads::default();
    let r = ArchiveReader::open(Meter {
        bytes: MemorySource(fixture()),
        reads: reads.clone(),
    })
    .unwrap();
    assert_eq!(r.list(None, None, 1).unwrap().entries.len(), 1);
    assert_eq!(r.stat("entry").unwrap().size, 22);
    assert!(
        reads
            .lock()
            .unwrap()
            .iter()
            .all(|&(p, n)| p >= 80 || p + n as u64 <= 64)
    );
    reads.lock().unwrap().clear();
    assert_eq!(r.read_range("entry", 4, 3).unwrap(), b"dse");
    assert_eq!(*reads.lock().unwrap(), [(75, 5), (69, 6)]);
    reads.lock().unwrap().clear();
    assert_eq!(r.read_range("entry", 16, 6).unwrap(), b"second");
    assert!(reads.lock().unwrap().is_empty());
    assert_eq!(r.inspect().unwrap().skipped_sections, vec![99]);
    r.verify_full().unwrap();
}

#[test]
fn corruption_only_affects_overlapping_ranges_and_is_never_cached() {
    let mut bytes = fixture();
    bytes[70] ^= 1; // second RAW chunk, referenced twice by the file.
    let reads = Reads::default();
    let reader = ArchiveReader::open(Meter {
        bytes: MemorySource(bytes),
        reads: reads.clone(),
    })
    .unwrap();
    reads.lock().unwrap().clear();
    assert_eq!(reader.read_range("entry", 2, 2).unwrap(), b"ir");
    assert_eq!(reader.range_decode_bound("entry", 4, 2).unwrap(), 11);
    assert!(matches!(
        reader.read_range("entry", 4, 2),
        Err(Error::Invalid(_))
    ));
    assert!(matches!(
        reader.read_range("entry", 16, 1),
        Err(Error::Invalid(_))
    ));
    assert_eq!(*reads.lock().unwrap(), [(75, 5), (69, 6), (69, 6)]);
}

const DICTIONARY_FIXTURE: &[u8] = include_bytes!("../../../fixtures/dictionary-0.1.aiarc");

fn metered_dictionary_reader() -> (ArchiveReader<Meter>, Reads) {
    let reads = Reads::default();
    let reader = ArchiveReader::open_with_limits(
        Meter {
            bytes: MemorySource(DICTIONARY_FIXTURE.to_vec()),
            reads: reads.clone(),
        },
        ReadLimits {
            cache_bytes: 0,
            ..ReadLimits::default()
        },
    )
    .unwrap();
    (reader, reads)
}

#[test]
fn dictionary_vector_fetches_only_needed_bytes_and_keeps_dictionary_with_chunk_cache_off() {
    let (reader, reads) = metered_dictionary_reader();
    assert_eq!(reader.data_range(), 64..179);
    assert_eq!(reader.zstd_dictionary_range(), Some(570..4666));
    let structure_reads = std::mem::take(&mut *reads.lock().unwrap());
    for (offset, length) in structure_reads {
        let end = offset + length as u64;
        for region in [64..179, 570..4666] {
            assert!(end <= region.start || offset >= region.end);
        }
    }

    assert_eq!(reader.list(None, None, 10).unwrap().entries.len(), 4);
    assert_eq!(reader.stat("dict-a.py").unwrap().size, 225);
    let info = reader.inspect().unwrap();
    assert!(info.has_zstd_dictionary);
    assert_eq!(
        (
            info.raw_chunks,
            info.zstd_chunks,
            info.zstd_dictionary_chunks
        ),
        (1, 1, Some(2))
    );
    assert!(info.skipped_sections.is_empty());
    assert!(reads.lock().unwrap().is_empty());

    assert_eq!(
        reader.read_range("raw.bin", 1, 3).unwrap(),
        [0x21, 0x49, 0xf1]
    );
    assert_eq!(std::mem::take(&mut *reads.lock().unwrap()), [(173, 6)]);
    assert_eq!(reader.read_range("plain.txt", 0, 8).unwrap(), b"standard");
    assert_eq!(std::mem::take(&mut *reads.lock().unwrap()), [(122, 51)]);

    assert_eq!(
        reader.read_range("dict-a.py", 0, 15).unwrap(),
        b"def transform_4"
    );
    let mut cold = std::mem::take(&mut *reads.lock().unwrap());
    cold.sort_unstable();
    assert_eq!(cold, [(64, 29), (570, 4096)]);
    assert_eq!(
        reader.read_range("dict-b.py", 0, 15).unwrap(),
        b"def transform_6"
    );
    assert_eq!(std::mem::take(&mut *reads.lock().unwrap()), [(93, 29)]);
    reader.verify_full().unwrap();
    assert_eq!(
        *reads.lock().unwrap(),
        [(64, 29), (93, 29), (122, 51), (173, 6)]
    );
}

#[test]
fn concurrent_cold_dictionary_reads_share_one_fetch() {
    let (reader, reads) = metered_dictionary_reader();
    reads.lock().unwrap().clear();
    let barrier = std::sync::Barrier::new(2);
    std::thread::scope(|workers| {
        for (path, digit) in [("dict-a.py", b'4'), ("dict-b.py", b'6')] {
            let (reader, barrier) = (&reader, &barrier);
            workers.spawn(move || {
                barrier.wait();
                assert_eq!(reader.read_range(path, 14, 1).unwrap(), [digit]);
            });
        }
    });
    let mut fetched = std::mem::take(&mut *reads.lock().unwrap());
    fetched.sort_unstable();
    assert_eq!(fetched, [(64, 29), (93, 29), (570, 4096)]);
}

#[test]
fn structure_skips_payload_but_full_hashes_optional_and_raw_sections() {
    for where_to_flip in [65, fixture().len() - 96 - (8 + 64 * 3) - 1] {
        let mut bytes = fixture();
        bytes[where_to_flip] ^= 1;
        let r = ArchiveReader::open(MemorySource(bytes)).unwrap();
        assert!(matches!(r.verify_full(), Err(Error::Invalid(_))));
    }
}

#[test]
fn zstd_frame_contract_and_raw_digest() {
    let plain = vec![42; 8192];
    let good = zstd::bulk::compress(&plain, 3).unwrap();
    let decode = |bytes: &[u8], n: usize| {
        let mut c = record(1, 64, &plain, bytes.len(), 1);
        c.raw_len = n as u32;
        decode_chunk(bytes, &c)
    };
    assert_eq!(decode(&good, 8192).unwrap(), plain);
    assert!(decode(&good, 8191).is_err());
    assert!(decode(&good, 8193).is_err());
    let mut joined = good.clone();
    joined.extend(&good);
    assert!(decode(&joined, 8192).is_err());
    let mut tail = good.clone();
    tail.push(0);
    assert!(decode(&tail, 8192).is_err());
    assert!(decode(&good[..good.len() - 1], 8192).is_err());
    let too_large_window = [0x28, 0xb5, 0x2f, 0xfd, 0x00, 0x70, 0x01, 0x00, 0x00];
    assert!(matches!(
        decode(&too_large_window, 8192),
        Err(Error::Limit(_))
    ));
    let mut hash = record(1, 64, &plain, good.len(), 1);
    hash.digest[0] ^= 1;
    assert!(decode_chunk(&good, &hash).is_err());
    // An unknown content size is legal. The bounded sink must still reject
    // a declared raw_len smaller than the frame's actual output.
    let stream = zstd::stream::encode_all(plain.as_slice(), 3).unwrap();
    assert!(
        zstd::zstd_safe::get_frame_content_size(&stream)
            .unwrap()
            .is_none()
    );
    assert_eq!(decode(&stream, 8192).unwrap(), plain);
    assert!(decode(&stream, 4096).is_err());
}

#[test]
fn per_reader_limits_and_invalid_ranges() {
    let tiny = ReadLimits {
        range_bytes: 2,
        cache_bytes: 0,
        ..Default::default()
    };
    let r = ArchiveReader::open_with_limits(MemorySource(fixture()), tiny).unwrap();
    assert!(matches!(r.read_range("entry", 0, 3), Err(Error::Limit(_))));
    assert!(r.read_range("entry", u64::MAX, 1).is_err());
    assert!(r.read_range("entry", 23, 0).is_err());
    assert!(r.read_range("entry", 22, 0).unwrap().is_empty());
    assert!(
        ArchiveReader::open_with_limits(
            MemorySource(fixture()),
            ReadLimits {
                metadata_bytes: 1,
                ..tiny
            }
        )
        .is_err()
    );
}

proptest! {
    #[test]
    fn every_in_bounds_range_equals_the_original(start in 0usize..=22, n in 0usize..=22) {
        let expected=b"thirdsecondfirstsecond";
        let len=n.min(expected.len()-start);
        let r=ArchiveReader::open(MemorySource(fixture())).unwrap();
        prop_assert_eq!(r.read_range("entry",start as u64,len as u64).unwrap(), &expected[start..start+len]);
        let chunk_lengths = [5, 6, 5, 6];
        let mut position = 0;
        let mut bound = 0;
        for chunk in chunk_lengths {
            if len != 0 && position < start + len && position + chunk > start {
                bound += chunk;
            }
            position += chunk;
        }
        prop_assert_eq!(r.range_decode_bound("entry",start as u64,len as u64).unwrap(), bound as u64);
    }
}

#[test]
fn unchanged_handle_required_even_on_cache_hits() {
    let tmp = tempfile::NamedTempFile::new().unwrap();
    std::fs::write(tmp.path(), fixture()).unwrap();
    let r = ArchiveReader::open(aiarc_core::LocalFile::open(tmp.path()).unwrap()).unwrap();
    r.read_range("entry", 0, 2).unwrap();
    tmp.as_file().set_len(0).unwrap();
    assert!(r.read_range("entry", 0, 2).is_err());
    assert!(r.list(None, None, 1).is_err());
}

#[test]
fn writer_deduplicates_shifted_data_and_mixes_codecs() {
    use aiarc_core::{LocalFile, PackOptions, pack_directory};
    use std::collections::HashSet;
    use std::fs;
    let tmp = tempfile::tempdir().unwrap();
    let work = tmp.path().canonicalize().unwrap();
    let input = work.join("input");
    fs::create_dir(&input).unwrap();
    let mut original = vec![0; 2 << 20];
    blake3::Hasher::new()
        .update(b"stable T02 pseudorandom source")
        .finalize_xof()
        .fill(&mut original);
    fs::write(input.join("a"), &original).unwrap();
    fs::write(input.join("b"), &original).unwrap();
    let mut shifted = b"insertion before the first chunk".to_vec();
    shifted.extend(&original);
    fs::write(input.join("c"), &shifted).unwrap();
    fs::write(input.join("zeros"), vec![0; 1 << 20]).unwrap();
    let archive = work.join("data.aiarc");
    pack_directory(&input, &archive, &PackOptions::default()).unwrap();
    let r = ArchiveReader::open(LocalFile::open(&archive).unwrap()).unwrap();
    let a = &r.stat("a").unwrap().chunk_ids;
    assert_eq!(a, &r.stat("b").unwrap().chunk_ids);
    let c = &r.stat("c").unwrap().chunk_ids;
    let a_ids: HashSet<_> = a.iter().collect();
    assert_ne!(a, c);
    assert!(c.iter().any(|id| a_ids.contains(id)));
    let i = r.inspect().unwrap();
    assert!(i.raw_chunks > 0 && i.zstd_chunks > 0);
    assert!(i.unique_raw_bytes < i.logical_size);
    assert!(r.verify_full().is_ok());
    let mut copy = Vec::new();
    r.copy_file_to("c", &mut copy).unwrap();
    assert_eq!(copy, shifted);
}
