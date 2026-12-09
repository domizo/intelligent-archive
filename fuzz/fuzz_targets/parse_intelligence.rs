#![no_main]
use aiarc_core::{ArchiveReader, INTELLIGENCE_INDEX, MemorySource, ReadLimits};
use aiarc_format::{
    FOOTER_LEN, Section, encode_directory, encode_footer, parse_directory, parse_footer,
};
use aiarc_intelligence::{Evidence, SearchIndex, SearchMode, SearchRequest, vector::VectorIndex};
use libfuzzer_sys::fuzz_target;
use std::sync::OnceLock;

const LIMIT: usize = 1 << 16;
const GOLDEN: &[u8] = include_bytes!("../../fixtures/intelligence-1.aiarc");

fn golden_segments() -> &'static [Evidence] {
    static RECORDS: OnceLock<Vec<Evidence>> = OnceLock::new();
    RECORDS.get_or_init(|| {
        let reader = ArchiveReader::open(MemorySource(GOLDEN.to_vec())).expect("project fixture");
        let records = SearchIndex::load(&reader)
            .expect("golden index")
            .segments()
            .to_vec();
        let seed = include_bytes!("../seeds-intelligence/vector-1");
        assert_eq!(
            VectorIndex::decode(seed, &records)
                .expect("positive seed")
                .indexed_rows(),
            1
        );
        records
    })
}

// Wrap a bounded candidate database in the project's fixed Basic fixture using
// the real writer's directory/footer encoders so mutations reach the SQLite reader.
fn small_archive(database: &[u8]) -> Vec<u8> {
    const BASIC: &[u8] = include_bytes!("../../fixtures/basic-0.1.aiarc");
    static PREFIX: OnceLock<(&[u8], Vec<Section>)> = OnceLock::new();
    let (prefix, sections) = PREFIX.get_or_init(|| {
        let end = BASIC.len() - FOOTER_LEN;
        let footer = parse_footer(&BASIC[end..], BASIC.len() as u64).expect("fixture footer");
        let cut = footer.dir_offset as usize;
        let entries = parse_directory(&BASIC[cut..end], &footer).expect("fixture sections");
        (&BASIC[..cut], entries)
    });
    let mut sections = sections.clone();
    sections.push(Section {
        type_id: INTELLIGENCE_INDEX,
        flags: 0,
        offset: prefix.len() as u64,
        length: database.len() as u64,
        stored_digest: *blake3::hash(database).as_bytes(),
    });
    let mut output = prefix.to_vec();
    output.extend_from_slice(database);
    let directory = encode_directory(&sections).expect("bounded section encoding");
    let footer = encode_footer(output.len() as u64, &directory).expect("bounded footer");
    output.extend_from_slice(&directory);
    output.extend_from_slice(&footer);
    output
}

fuzz_target!(|bytes: &[u8]| {
    if bytes.len() > LIMIT {
        return;
    }
    if bytes.starts_with(b"IAVEC001") {
        if let Ok(vectors) = VectorIndex::decode(bytes, golden_segments()) {
            let encoded = vectors.encode().expect("validated vector encoding");
            let reopened =
                VectorIndex::decode(&encoded, golden_segments()).expect("vector round trip");
            assert_eq!(vectors.indexed_rows(), reopened.indexed_rows());
        }
        return;
    }
    let archive = if bytes.starts_with(b"SQLite format 3\0") {
        small_archive(bytes)
    } else {
        bytes.to_vec()
    };
    let limits = ReadLimits {
        archive_bytes: (LIMIT + 1024) as u64,
        metadata_bytes: 8192,
        cache_bytes: 0,
        range_bytes: 1024,
    };
    let Ok(reader) = ArchiveReader::open_with_memory_limit(MemorySource(archive), limits, 65536)
    else {
        return;
    };
    let Ok(index) = SearchIndex::load(&reader) else {
        return;
    };
    let request = SearchRequest {
        query: "hello".into(),
        mode: SearchMode::Fulltext,
        top_k: 1,
        allow_fallback: true,
        ..Default::default()
    };
    if let Ok(response) = index.search(&reader, &request) {
        assert!(response.results.len() <= 1);
        for record in response.results {
            let _ = index.summary(record.file_id);
            let _ = index.read_text(record.file_id, record.segment_id.as_deref(), 0, 128);
        }
    }
});
