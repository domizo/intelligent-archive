use aiarc_core::{
    ArchiveReader, Error, INTELLIGENCE_INDEX, LocalFile, MemorySource, ReadAt, Result,
};
use aiarc_format::{Section, encode_directory, encode_footer, parse_directory, parse_footer};
use std::{
    fs,
    sync::{Arc, Mutex},
};

const BASIC: &[u8] = include_bytes!("../../../fixtures/basic-0.1.aiarc");
const PREVIEW: &[u8] = include_bytes!("../../../fixtures/preview-1.aiarc");

fn directory(archive: &[u8]) -> (usize, Vec<Section>) {
    let tail = archive.len() - 96;
    let footer = parse_footer(&archive[tail..], archive.len() as u64).unwrap();
    let offset = footer.dir_offset as usize;
    (
        offset,
        parse_directory(&archive[offset..tail], &footer).unwrap(),
    )
}

fn append(archive: &[u8], id: u32, bytes: &[u8]) -> Vec<u8> {
    let (offset, mut rows) = directory(archive);
    let mut out = archive[..offset].to_vec();
    rows.push(Section {
        type_id: id,
        flags: 0,
        offset: offset as u64,
        length: bytes.len() as u64,
        stored_digest: *blake3::hash(bytes).as_bytes(),
    });
    out.extend_from_slice(bytes);
    let rows = encode_directory(&rows).unwrap();
    let footer = encode_footer(out.len() as u64, &rows).unwrap();
    out.extend(rows);
    out.extend(footer);
    out
}

struct Observed {
    data: MemorySource,
    calls: Arc<Mutex<Vec<(u64, usize)>>>,
}
impl ReadAt for Observed {
    fn len(&self) -> Result<u64> {
        self.data.len()
    }
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        self.calls.lock().unwrap().push((offset, buf.len()));
        self.data.read_exact_at(offset, buf)
    }
}

#[test]
fn index_is_lazy_bounded_and_independently_verified() {
    let payload = b"opaque to the Basic reader";
    let mut bytes = append(PREVIEW, INTELLIGENCE_INDEX, payload);
    let (index_start, _) = directory(PREVIEW);
    let calls = Arc::new(Mutex::new(Vec::new()));
    let reader = ArchiveReader::open(Observed {
        data: MemorySource(bytes.clone()),
        calls: calls.clone(),
    })
    .unwrap();
    let info = reader.inspect().unwrap();
    assert!(info.has_preview && info.has_intelligence_index);
    assert_eq!(info.profile, "Intelligence");
    for &(offset, count) in calls.lock().unwrap().iter() {
        assert!(
            offset + count as u64 <= index_start as u64
                || offset >= (index_start + payload.len()) as u64
        );
    }
    calls.lock().unwrap().clear();
    assert!(matches!(
        reader.read_optional_section(INTELLIGENCE_INDEX, payload.len() - 1),
        Err(Error::Limit(_))
    ));
    assert!(matches!(
        reader.read_optional_section(1, 1024),
        Err(Error::Policy(_))
    ));
    assert!(reader.read_optional_section(0x301, 1024).unwrap().is_none());
    assert!(calls.lock().unwrap().is_empty());
    assert_eq!(
        reader
            .read_optional_section(INTELLIGENCE_INDEX, payload.len())
            .unwrap()
            .unwrap(),
        payload
    );
    assert_eq!(
        *calls.lock().unwrap(),
        [(index_start as u64, payload.len())]
    );
    bytes[index_start] ^= 1;
    let broken = ArchiveReader::open(MemorySource(bytes)).unwrap();
    assert!(matches!(
        broken.read_optional_section(INTELLIGENCE_INDEX, 1024),
        Err(Error::Invalid(_))
    ));
    assert!(broken.verify_full().is_err());
    assert_eq!(broken.read_range("docs/a.txt", 0, 6).unwrap(), b"hello\n");
}

#[test]
fn reindex_preserves_all_other_sections_and_repairs_a_bad_old_index() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path().canonicalize().unwrap();
    let mut source = append(PREVIEW, 7000, b"future extension with unknown offsets");
    source[24] = 0x80; // Valid unknown header flag.
    let mut old = append(&source, INTELLIGENCE_INDEX, b"previous private text");
    let (offset, _) = directory(&source);
    old[offset] ^= 1;
    let input = root.join("existing.aiarc");
    fs::write(&input, &old).unwrap();
    let reader = ArchiveReader::open(LocalFile::open(&input).unwrap()).unwrap();
    assert!(matches!(
        reader.write_intelligence_archive(&input, b"replace"),
        Err(Error::Policy(_))
    ));
    let output = root.join("new.aiarc");
    reader
        .write_intelligence_archive(&output, b"new index")
        .unwrap();
    assert_eq!(fs::read(&input).unwrap(), old);
    assert_eq!(
        fs::read(&output).unwrap(),
        append(&source, INTELLIGENCE_INDEX, b"new index")
    );
    let copy = ArchiveReader::open(LocalFile::open(&output).unwrap()).unwrap();
    assert_eq!(copy.metadata_digest(), reader.metadata_digest());
    assert_eq!(copy.preview(2).unwrap().unwrap().payload, b"hello\n");
    assert_eq!(copy.read_range("docs/a.txt", 0, 6).unwrap(), b"hello\n");
    assert_eq!(copy.inspect().unwrap().skipped_sections, [7000]);
    copy.verify_full().unwrap();
}

#[test]
fn failed_update_never_publishes_or_clobbers() {
    let temp = tempfile::tempdir().unwrap();
    let parent = temp.path().canonicalize().unwrap();
    let output = parent.join("new.aiarc");
    let mut corrupt_original = BASIC.to_vec();
    corrupt_original[64] ^= 1;
    let corrupt = ArchiveReader::open(MemorySource(corrupt_original)).unwrap();
    assert!(matches!(
        corrupt.write_intelligence_archive(&output, b"new index"),
        Err(Error::Invalid(_))
    ));
    assert_eq!(fs::read_dir(&parent).unwrap().count(), 0);
    let interleaved = append(&append(BASIC, INTELLIGENCE_INDEX, b"old"), 7000, b"other");
    let with_future = ArchiveReader::open(MemorySource(interleaved)).unwrap();
    assert!(matches!(
        with_future.write_intelligence_archive(&output, b"new index"),
        Err(Error::Unsupported(_))
    ));
    assert!(!output.exists());

    fs::write(&output, b"already present").unwrap();
    let basic = ArchiveReader::open(MemorySource(BASIC.to_vec())).unwrap();
    assert!(matches!(
        basic.write_intelligence_archive(&output, b"new index"),
        Err(Error::Policy(_))
    ));
    assert_eq!(fs::read(&output).unwrap(), b"already present");
}

#[test]
fn independently_generated_sqlite_vector_retains_basic_metadata_and_original() {
    let fixture = include_bytes!("../../../fixtures/intelligence-1.aiarc");
    let index = ArchiveReader::open(MemorySource(fixture.to_vec())).unwrap();
    let basic = ArchiveReader::open(MemorySource(BASIC.to_vec())).unwrap();
    assert_eq!(index.metadata_digest(), basic.metadata_digest());
    assert!(!index.inspect().unwrap().has_preview);
    let sqlite = index
        .read_optional_section(INTELLIGENCE_INDEX, 49152)
        .unwrap()
        .unwrap();
    assert_eq!(sqlite.len(), 49152);
    assert_eq!(&sqlite[..16], b"SQLite format 3\0");
    let temp = tempfile::tempdir().unwrap();
    let output = temp.path().canonicalize().unwrap().join("indexed.aiarc");
    basic.write_intelligence_archive(&output, &sqlite).unwrap();
    assert_eq!(fs::read(output).unwrap(), fixture);
    assert_eq!(index.read_range("docs/a.txt", 0, 6).unwrap(), b"hello\n");
}
