#![no_main]
use aiarc_core::{ArchiveReader, MemorySource};
use aiarc_intelligence::{Filters, SearchIndex, SearchMode, SearchRequest, access, direct_search};
use libfuzzer_sys::fuzz_target;

const ORIGINAL: &[u8] = b"hello\n";
const FIXTURE: &[u8] = include_bytes!("../../fixtures/basic-0.1.aiarc");

fuzz_target!(|input: &[u8]| {
    if input.len() < 10 || input.len() > 300 {
        return;
    }
    let archive = ArchiveReader::open(MemorySource(FIXTURE.to_vec())).unwrap();
    let idx = SearchIndex::metadata_only(&archive).unwrap();
    let offset = u64::from_le_bytes(input[..8].try_into().unwrap());
    let length = usize::from(input[8]);
    if let Ok(v) = access::read_text(&archive, "docs/a.txt", offset, length) {
        let start = usize::try_from(offset).unwrap();
        let end = v["locator"]["end"].as_u64().unwrap() as usize;
        assert_eq!(
            v["text"].as_str().unwrap().as_bytes(),
            &ORIGINAL[start..end]
        );
        assert!(end - start <= length);
    }
    if let Ok(s) = std::str::from_utf8(&input[10..]) {
        let request = SearchRequest {
            query: s.to_owned(),
            mode: SearchMode::Literal,
            top_k: usize::from(input[9]),
            filters: Filters {
                prefix: Some("docs".into()),
                ..Default::default()
            },
            allow_fallback: false,
        };
        if let Ok(page) = direct_search::search(
            &archive,
            &idx,
            &request,
            None,
            true,
            &mut direct_search::ScanBudget::default(),
        ) {
            assert!(page.results.len() <= request.top_k);
            for hit in page.results {
                let loc = hit.locator.unwrap();
                assert_eq!(
                    &ORIGINAL[loc.start as usize..loc.end as usize],
                    s.as_bytes()
                );
            }
        }
        let _ = archive.list(Some(s), Some(s), length);
    }
});
