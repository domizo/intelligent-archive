use aiarc_core::{
    ArchiveReader, ChunkRecord, Error, LocalFile, MemorySource, PackOptions, ReadAt, Result,
    pack_directory,
};
use aiarc_intelligence::{SearchIndex, access};
use std::{fs, sync::Mutex};

const BASIC: &[u8] = include_bytes!("../../../fixtures/basic-0.1.aiarc");

#[derive(Default)]
struct Trace {
    reads: Vec<(u64, usize)>,
    decoded: Vec<(u64, u32)>,
    hits: usize,
    remaining: u64,
}

struct Meter {
    bytes: MemorySource,
    trace: Mutex<Trace>,
}

impl ReadAt for Meter {
    fn len(&self) -> Result<u64> {
        self.bytes.len()
    }
    fn read_exact_at(&self, offset: u64, dst: &mut [u8]) -> Result<()> {
        self.trace.lock().unwrap().reads.push((offset, dst.len()));
        self.bytes.read_exact_at(offset, dst)
    }
    fn before_chunk(&self, chunk: &ChunkRecord, cache_hit: bool) -> Result<()> {
        let mut trace = self.trace.lock().unwrap();
        if cache_hit {
            trace.hits += 1;
        } else {
            trace.remaining = trace
                .remaining
                .checked_sub(u64::from(chunk.raw_len))
                .ok_or(Error::Limit("test decode budget"))?;
            trace.decoded.push((chunk.id, chunk.raw_len));
        }
        Ok(())
    }
}

#[test]
fn golden_basic_bootstrap_then_budgeted_exact_read() {
    let source = Meter {
        bytes: MemorySource(BASIC.to_vec()),
        trace: Mutex::default(),
    };
    let reader = ArchiveReader::open(&source).unwrap();
    let index = SearchIndex::metadata_only(&reader).unwrap();
    let boot = access::bootstrap(&reader, "archive-1", &index, None).unwrap();
    assert_eq!(boot["capabilities"]["read_text"], true);
    assert_eq!(boot["capabilities"]["fulltext_search"], false);
    assert_eq!(boot["profile"], "basic");
    assert_eq!(boot["archive_identity"]["generation"], 1);
    assert_eq!(
        boot["archive_identity"]["directory_digest"],
        blake3::Hash::from_bytes(reader.directory_digest())
            .to_hex()
            .as_str()
    );
    assert_eq!(boot["file_count"], 1);
    assert!(boot.to_string().len() < 16 << 10);

    let file = access::resolve(&reader, None, Some("docs/a.txt")).unwrap();
    assert_eq!(access::resolve(&reader, Some(file.id), None).unwrap(), file);
    assert!(access::resolve(&reader, Some(file.id), Some("docs/a.txt")).is_err());
    for id in [0, u64::MAX] {
        assert!(access::resolve(&reader, Some(id), None).is_err());
    }
    let data = reader.data_range();
    assert_eq!(reader.list(None, None, 100).unwrap().entries.len(), 2);
    let bound = reader.range_decode_bound("docs/a.txt", 1, 2).unwrap();
    assert_eq!(bound, file.size);
    assert_eq!(
        reader
            .range_decode_bound("docs/a.txt", file.size, 0)
            .unwrap(),
        0
    );
    assert!(
        reader
            .range_decode_bound("docs/a.txt", u64::MAX, 2)
            .is_err()
    );
    assert!(access::read_text(&reader, "docs/a.txt", 1, 2).is_err());
    {
        let mut trace = source.trace.lock().unwrap();
        assert!(
            trace
                .reads
                .iter()
                .all(|(o, n)| *o >= data.end || o + *n as u64 <= data.start)
        );
        assert!(trace.decoded.is_empty());
        trace.reads.clear();
        trace.remaining = bound;
    }
    let slice = access::read_text(&reader, "docs/a.txt", 1, 2).unwrap();
    assert_eq!(slice["text"], "el");
    assert_eq!(
        slice["source_digest"],
        access::metadata(file)["source_digest"]
    );
    assert_eq!(slice["locator"]["start"], 1);
    assert_eq!(slice["locator"]["end"], 3);
    assert_eq!(slice["next_offset"], 3);
    assert_eq!(slice["integrity"]["file_verified"], false);
    assert_eq!(reader.read_range("docs/a.txt", 3, 2).unwrap(), b"lo");
    let trace = source.trace.lock().unwrap();
    assert_eq!(trace.decoded, [(1, 6)]);
    assert_eq!(trace.hits, 1);
    assert_eq!(trace.reads, [(data.start, 6)]);
}

#[test]
fn direct_utf8_windows_preserve_bytes_and_make_progress() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path().canonicalize().unwrap();
    let input = root.join("input");
    fs::create_dir(&input).unwrap();
    let original = format!("\u{feff}A\r\n日🌱{}末", "日".repeat(200_000));
    fs::write(input.join("README.md"), original.as_bytes()).unwrap();
    fs::write(input.join("empty.txt"), []).unwrap();
    fs::write(input.join("bad.txt"), [b'A', 0xff]).unwrap();
    fs::write(input.join("unterminated.txt"), [b'A', 0xe3, 0x81]).unwrap();
    fs::write(input.join("binary.txt"), [b'A', 0]).unwrap();
    fs::create_dir(input.join("dir")).unwrap();
    let archive = root.join("direct.aiarc");
    pack_directory(&input, &archive, &PackOptions::default()).unwrap();
    let reader = ArchiveReader::open(LocalFile::open_nofollow(&archive).unwrap()).unwrap();
    let index = SearchIndex::metadata_only(&reader).unwrap();
    let boot = access::bootstrap(&reader, "unique", &index, None).unwrap();
    assert_eq!(
        boot["context_entrypoints"],
        serde_json::json!(["README.md"])
    );
    let file = reader.stat("README.md").unwrap();
    assert!(file.chunk_ids.len() > 1);
    let boundary = u64::from(reader.chunks()[file.chunk_ids[0] as usize - 1].raw_len);
    let from = original.floor_char_boundary(boundary as usize - 5);
    let across = access::read_text(&reader, "README.md", from as u64, 18).unwrap();
    assert_eq!(across["text"], &original[from..from + 18]);
    let first = access::read_text(&reader, "README.md", 0, 8).unwrap();
    assert_eq!(first["text"], "\u{feff}A\r\n");
    assert_eq!(first["next_offset"], 6);
    assert!(access::read_text(&reader, "README.md", 1, 4).is_err());
    assert!(access::read_text(&reader, "README.md", 6, 2).is_err());

    let mut offset = 0;
    let mut rebuilt = Vec::new();
    loop {
        let view = access::read_text(&reader, "README.md", offset, 65536).unwrap();
        let text = view["text"].as_str().unwrap();
        rebuilt.extend_from_slice(text.as_bytes());
        assert_eq!(view["locator"]["start"], offset);
        offset += text.len() as u64;
        assert_eq!(view["locator"]["end"], offset);
        if view["next_offset"].is_null() {
            break;
        }
        assert_eq!(view["next_offset"], offset);
    }
    assert_eq!(rebuilt, original.as_bytes());
    let empty = access::read_text(&reader, "empty.txt", 0, 1).unwrap();
    assert_eq!(empty["text"], "");
    assert!(empty["next_offset"].is_null());
    assert_eq!(empty["integrity"]["status"], "structure_verified");
    for (path, offset, limit) in [
        ("bad.txt", 0, 9),
        ("unterminated.txt", 0, 9),
        ("binary.txt", 0, 9),
        ("dir", 0, 1),
        ("README.md", u64::MAX, 1),
        ("empty.txt", 0, 65537),
        ("empty.txt", 0, 0),
    ] {
        assert!(
            access::read_text(&reader, path, offset, limit).is_err(),
            "{path}"
        );
    }
}

#[cfg(unix)]
#[test]
fn nofollow_open_rejects_symlink_entries_and_ancestors() {
    use std::os::unix::fs::symlink;
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path().canonicalize().unwrap();
    let directory = root.join("dir");
    fs::create_dir(&directory).unwrap();
    let file = directory.join("file");
    fs::write(&file, BASIC).unwrap();
    symlink(&directory, root.join("dir-link")).unwrap();
    symlink(&file, root.join("file-link")).unwrap();
    assert!(LocalFile::open_nofollow(&file).is_ok());
    for bad in [
        directory,
        root.join("dir-link/file"),
        root.join("file-link"),
        root.join("dir/../dir/file"),
    ] {
        assert!(LocalFile::open_nofollow(&bad).is_err());
    }
}
