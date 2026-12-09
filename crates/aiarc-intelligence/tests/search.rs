use aiarc_core::{ArchiveReader, LocalFile, MemorySource, PackOptions, pack_directory};
use aiarc_intelligence::{
    Filters, IndexOptions, SearchIndex, SearchMode, SearchRequest, build_index,
};
use std::{fs, path::Path};

fn open(path: &Path) -> ArchiveReader<LocalFile> {
    ArchiveReader::open(LocalFile::open(path).unwrap()).unwrap()
}
fn query(text: &str, mode: SearchMode) -> SearchRequest {
    SearchRequest {
        query: text.into(),
        mode,
        ..Default::default()
    }
}

#[test]
fn independent_golden_and_missing_basic() {
    let r = ArchiveReader::open(MemorySource(
        include_bytes!("../../../fixtures/intelligence-1.aiarc").to_vec(),
    ))
    .unwrap();
    let index = SearchIndex::load(&r).unwrap();
    assert_eq!(index.status, "ready");
    let response = index
        .search(&r, &query("hello", SearchMode::Fulltext))
        .unwrap();
    assert_eq!(response.results[0].path, "docs/a.txt");
    assert_eq!(response.results[0].text, "hello\n");
    assert!(
        index
            .summary(response.results[0].file_id)
            .unwrap()
            .is_none()
    );
    let basic = ArchiveReader::open(MemorySource(
        include_bytes!("../../../fixtures/basic-0.1.aiarc").to_vec(),
    ))
    .unwrap();
    let missing = SearchIndex::load(&basic).unwrap();
    assert_eq!(missing.status, "missing");
    let response = missing
        .search(&basic, &query("a.txt", SearchMode::Auto))
        .unwrap();
    assert_eq!(response.route, ["metadata"]);
    assert!(!response.results[0].is_derived);
}

#[test]
fn opt_in_bilingual_and_provenance() {
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let src = work.join("source");
    fs::create_dir_all(src.join("notes")).unwrap();
    let japanese = "森の記録：東京中央図書館。\n".repeat(75);
    fs::write(src.join("notes/story.md"), &japanese).unwrap();
    fs::write(src.join("notes/data.json"), r#"{"subject":"blue archive"}"#).unwrap();
    fs::write(
        src.join("notes/src.rs"),
        "// Green archive component \nfn main() {}",
    )
    .unwrap();
    fs::write(src.join("notes/data.bin"), b"binary").unwrap();
    fs::write(src.join("notes/invalid.txt"), [0xff]).unwrap();
    fs::write(src.join("secret.txt"), "private material").unwrap();
    let basic = work.join("base.aiarc");
    pack_directory(&src, &basic, &PackOptions::default()).unwrap();
    let r = open(&basic);
    assert!(build_index(&r, &IndexOptions::default()).is_err());
    let (db, counts) = build_index(
        &r,
        &IndexOptions {
            paths: vec!["notes".into()],
            summaries: true,
            ..Default::default()
        },
    )
    .unwrap();
    assert_eq!(
        (
            counts.total_files,
            counts.selected,
            counts.indexed,
            counts.failed,
            counts.unsupported,
            counts.excluded
        ),
        (6, 5, 3, 1, 1, 1)
    );
    let output = work.join("intelligence.aiarc");
    r.write_intelligence_archive(&output, &db).unwrap();
    let r = open(&output);
    let index = SearchIndex::load(&r).unwrap();
    assert_eq!(index.status, "ready");
    for (q, route) in [
        ("東京中央", "fts5_trigram"),
        ("図書", "short_literal"),
        ("aRChiVe", "fts5_unicode61"),
    ] {
        let result = index.search(&r, &query(q, SearchMode::Fulltext)).unwrap();
        assert!(!result.results.is_empty());
        assert_eq!(result.route, [route]);
        for e in result.results {
            let locator = e.locator.unwrap();
            let raw = r
                .read_range(&e.path, locator.start, locator.end - locator.start)
                .unwrap();
            assert_eq!(raw, e.text.as_bytes());
            assert!(e.is_derived && e.extractor.is_some() && e.segment_id.is_some());
        }
    }
    let entry = r.stat("notes/story.md").unwrap();
    let summary = index.summary(entry.id).unwrap().unwrap();
    assert!(summary.is_derived && summary.truncated);
    let first = index.read_text(entry.id, None, 0, 12).unwrap();
    assert_eq!(first["next_cursor"], 12);
    assert_eq!(first["record"]["text"], &japanese[..12]);
    assert!(index.read_text(entry.id, None, 1, 100).is_err());
    let mut q = query("archive", SearchMode::Semantic);
    assert!(index.search(&r, &q).is_err());
    q.allow_fallback = true;
    q.filters = Filters {
        extension: Some("rs".into()),
        ..Default::default()
    };
    let fallback = index.search(&r, &q).unwrap();
    assert_eq!(fallback.route, ["fts5_unicode61"]);
    assert_eq!(fallback.results.len(), 1);
    assert_eq!(fallback.results[0].path, "notes/src.rs");
    assert!(
        index
            .search(&r, &query("private", SearchMode::Literal))
            .unwrap()
            .results
            .is_empty()
    );
}

#[test]
fn damaged_or_stale_index_falls_back_to_metadata_only() {
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let r = ArchiveReader::open(MemorySource(
        include_bytes!("../../../fixtures/basic-0.1.aiarc").to_vec(),
    ))
    .unwrap();
    let (valid, _) = build_index(
        &r,
        &IndexOptions {
            all: true,
            ..Default::default()
        },
    )
    .unwrap();
    for (name, sql, expected) in [
        (
            "stale",
            "UPDATE index_info SET generation='previous'",
            "stale",
        ),
        (
            "content",
            "UPDATE documents SET body='other!' WHERE body IS NOT NULL",
            "corrupt",
        ),
        ("schema", "CREATE TABLE unrelated(value TEXT)", "corrupt"),
    ] {
        let mut foreign = rusqlite::Connection::open_in_memory().unwrap();
        foreign
            .deserialize_read_exact("main", &valid[..], valid.len(), false)
            .unwrap();
        foreign.execute_batch(sql).unwrap();
        let dest = work.join(format!("{name}.aiarc"));
        r.write_intelligence_archive(&dest, &foreign.serialize("main").unwrap())
            .unwrap();
        let r = open(&dest);
        let idx = SearchIndex::load(&r).unwrap();
        assert_eq!(idx.status, expected);
        let result = idx
            .search(&r, &query("docs/a.txt", SearchMode::Auto))
            .unwrap();
        assert_eq!(result.results[0].path, "docs/a.txt");
        assert!(
            idx.search(&r, &query("hello", SearchMode::Fulltext))
                .is_err()
        );
    }
}

#[test]
fn segment_boundary_literal_filters_and_metadata_only_io() {
    use std::sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
    };
    struct Meter(Vec<u8>, Arc<AtomicUsize>);
    impl aiarc_core::ReadAt for Meter {
        fn len(&self) -> aiarc_core::Result<u64> {
            Ok(self.0.len() as u64)
        }
        fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> aiarc_core::Result<()> {
            self.1.fetch_add(buf.len(), Ordering::Relaxed);
            buf.copy_from_slice(&self.0[offset as usize..offset as usize + buf.len()]);
            Ok(())
        }
    }
    let dir = tempfile::tempdir().unwrap();
    let work = dir.path().canonicalize().unwrap();
    let src = work.join("source");
    fs::create_dir(&src).unwrap();
    let needle = "0123456789abcdef".repeat(16);
    let body = format!("{}{}{}", "あ".repeat(650), needle, "z".repeat(250));
    fs::write(src.join("boundary.txt"), &body).unwrap();
    let basic = work.join("base.aiarc");
    pack_directory(&src, &basic, &PackOptions::default()).unwrap();
    let r = open(&basic);
    let (db, _) = build_index(
        &r,
        &IndexOptions {
            all: true,
            ..Default::default()
        },
    )
    .unwrap();
    let output = work.join("search.aiarc");
    r.write_intelligence_archive(&output, &db).unwrap();
    let bytes = Arc::new(AtomicUsize::new(0));
    let r = ArchiveReader::open(Meter(fs::read(output).unwrap(), bytes.clone())).unwrap();
    let before = bytes.load(Ordering::Relaxed);
    let metadata = SearchIndex::metadata_only(&r).unwrap();
    assert_eq!(metadata.status, "not_loaded");
    assert!(!metadata.coverage.known);
    let mut req = query("boundary.txt", SearchMode::Metadata);
    assert_eq!(metadata.search(&r, &req).unwrap().results.len(), 1);
    assert_eq!(bytes.load(Ordering::Relaxed), before);
    let idx = SearchIndex::load(&r).unwrap();
    let after_open = bytes.load(Ordering::Relaxed);
    req = query(&needle, SearchMode::Literal);
    let hits = idx.search(&r, &req).unwrap();
    assert!(!hits.results.is_empty());
    let e = &hits.results[0];
    let pos = e.locator.as_ref().unwrap();
    assert_eq!(&body[pos.start as usize..pos.end as usize], e.text);
    assert!(e.text.contains(&needle));
    req.filters.min_size = Some(1 << 20);
    assert!(idx.search(&r, &req).unwrap().results.is_empty());
    assert_eq!(bytes.load(Ordering::Relaxed), after_open);
}

#[test]
fn invalid_vector_cache_preserves_lexical_index() {
    let dir = tempfile::tempdir().unwrap();
    let work = dir.path().canonicalize().unwrap();
    let r = ArchiveReader::open(MemorySource(
        include_bytes!("../../../fixtures/basic-0.1.aiarc").to_vec(),
    ))
    .unwrap();
    let (valid, _) = build_index(
        &r,
        &IndexOptions {
            all: true,
            ..Default::default()
        },
    )
    .unwrap();
    let mut foreign = rusqlite::Connection::open_in_memory().unwrap();
    foreign
        .deserialize_read_exact("main", &valid[..], valid.len(), false)
        .unwrap();
    foreign
        .execute(
            "INSERT INTO vector_cache VALUES(1,?1)",
            [b"invalid vector data".as_slice()],
        )
        .unwrap();
    let dest = work.join("vector.aiarc");
    r.write_intelligence_archive(&dest, &foreign.serialize("main").unwrap())
        .unwrap();
    let r = open(&dest);
    let idx = SearchIndex::load(&r).unwrap();
    assert_eq!(idx.status, "ready");
    assert_eq!(idx.vector_status, "corrupt");
    assert!(
        !idx.search(&r, &query("hello", SearchMode::Fulltext))
            .unwrap()
            .results
            .is_empty()
    );
}
