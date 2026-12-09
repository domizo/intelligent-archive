use aiarc_core::{ArchiveReader, Error, MemorySource, PackOptions, ReadAt, Result, pack_directory};
use aiarc_intelligence::{
    Filters, IndexOptions, SearchIndex, SearchMode, SearchRequest,
    direct_search::{ScanBudget, build_sidecar, load_sidecar, search},
};
use std::{
    fs,
    ops::Range,
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

#[path = "../../../tests/support/private_index.rs"]
mod private_index;

struct RecordReads {
    source: MemorySource,
    reads: Arc<Mutex<Vec<Range<u64>>>>,
}
impl ReadAt for RecordReads {
    fn len(&self) -> Result<u64> {
        self.source.len()
    }
    fn read_exact_at(&self, offset: u64, out: &mut [u8]) -> Result<()> {
        self.reads
            .lock()
            .unwrap()
            .push(offset..offset + out.len() as u64);
        self.source.read_exact_at(offset, out)
    }
}
fn corpus(dir: &Path) -> (PathBuf, String) {
    let src = dir.join("original");
    fs::create_dir_all(src.join("src")).unwrap();
    // Split the first character of the known match across a 64 KiB scan window.
    let body = format!("{}猫語authentication☀\r\n最後", "x".repeat(65535));
    fs::write(src.join("src/auth.rs"), &body).unwrap();
    let mut invalid = format!("{}{}", "authentication", "x".repeat(66_000)).into_bytes();
    invalid.push(255);
    fs::write(src.join("src/bad.txt"), invalid).unwrap();
    fs::write(src.join("src/empty.txt"), []).unwrap();
    fs::write(src.join("src/data.bin"), b"\x07authentication").unwrap();
    fs::write(
        src.join("src/small.md"),
        "bounded authentication 見本の検索 認証",
    )
    .unwrap();
    let archive = dir.join("base.aiarc");
    pack_directory(&src, &archive, &PackOptions::default()).unwrap();
    (archive, body)
}
fn query(mode: SearchMode, query: &str) -> SearchRequest {
    SearchRequest {
        mode,
        query: query.into(),
        filters: Filters {
            prefix: Some("src".into()),
            ..Default::default()
        },
        ..Default::default()
    }
}
#[test]
fn streaming_literal_crosses_utf8_and_window_boundaries_without_accepting_binary() {
    let temp = tempfile::tempdir().unwrap();
    let (archive, body) = corpus(&temp.path().canonicalize().unwrap());
    let reader = ArchiveReader::open(MemorySource(fs::read(archive).unwrap())).unwrap();
    let index = SearchIndex::metadata_only(&reader).unwrap();
    for needle in [
        "x猫語",
        "猫",
        "猫語authentication",
        "entication☀\r\n最後",
        "最後",
    ] {
        let mut budget = ScanBudget::default();
        let answer = search(
            &reader,
            &index,
            &query(SearchMode::Literal, needle),
            None,
            true,
            &mut budget,
        )
        .unwrap();
        assert_eq!(answer.results.len(), 1, "{needle}");
        let hit = &answer.results[0];
        assert!(!hit.is_derived);
        let l = hit.locator.as_ref().unwrap();
        assert_eq!(&body[l.start as usize..l.end as usize], needle);
        assert_eq!(l.start, body.find(needle).unwrap() as u64);
        let scope = answer.scope_coverage.unwrap();
        assert_eq!(
            (
                scope.eligible_files,
                scope.searched_files,
                scope.unsupported_files
            ),
            (5, 3, 2)
        );
        assert_eq!(scope.scanned_bytes, budget.scanned_bytes());
        assert!(!scope.complete);
    }
    let q = query(SearchMode::Literal, "authentication");
    let result = search(&reader, &index, &q, None, true, &mut ScanBudget::default()).unwrap();
    assert_eq!(result.results.len(), 2);
    assert!(
        result
            .results
            .iter()
            .all(|r| matches!(r.path.as_str(), "src/auth.rs" | "src/small.md"))
    );
    assert!(search(&reader, &index, &q, None, false, &mut ScanBudget::default()).is_err());
    let mut no_scope = q.clone();
    no_scope.filters = Filters::default();
    assert!(
        search(
            &reader,
            &index,
            &no_scope,
            None,
            true,
            &mut ScanBudget::default()
        )
        .is_err()
    );
    let mut tiny = ScanBudget::new(65536, 1, Instant::now() + Duration::from_secs(10));
    let partial = search(&reader, &index, &q, None, true, &mut tiny).unwrap();
    let coverage = partial.scope_coverage.unwrap();
    assert_eq!(coverage.scanned_bytes, 65536);
    assert_eq!(coverage.stopped_by, Some("scan_budget"));
    assert!(partial.truncated && partial.results.is_empty() && !coverage.complete);
    let mut expired = ScanBudget::new(u64::MAX, usize::MAX, Instant::now());
    let stopped = search(&reader, &index, &q, None, true, &mut expired).unwrap();
    assert!(stopped.truncated && stopped.results.is_empty());
    assert_eq!(expired.scanned_bytes(), 0);
}
#[test]
fn explicit_private_index_is_bound_to_the_archive_and_queries_read_no_original_data() {
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let (archive, _) = corpus(&work);
    let original = fs::read(&archive).unwrap();
    let reads = Arc::new(Mutex::new(Vec::new()));
    let reader = ArchiveReader::open(RecordReads {
        source: MemorySource(original.clone()),
        reads: reads.clone(),
    })
    .unwrap();
    let private = private_index::create(&work);
    let path = private.join("index.iaidx");
    let options = IndexOptions {
        all: true,
        ..Default::default()
    };
    let (size, coverage) = build_sidecar(&reader, &options, &path).unwrap();
    assert_eq!(size, fs::metadata(&path).unwrap().len() as usize);
    assert_eq!(
        (coverage.indexed, coverage.failed, coverage.unsupported),
        (3, 1, 1)
    );
    let published = fs::read(&path).unwrap();
    assert!(build_sidecar(&reader, &options, &path).is_err());
    assert_eq!(fs::read(&path).unwrap(), published);
    let data = reader.data_range();
    reads.lock().unwrap().clear();
    let index = load_sidecar(&reader, &path).unwrap();
    for q in ["authentication", "見本の検索", "認証"] {
        let answer = search(
            &reader,
            &index,
            &query(SearchMode::Fulltext, q),
            None,
            false,
            &mut ScanBudget::default(),
        )
        .unwrap();
        assert!(answer.results.iter().any(|r| r.path == "src/small.md"));
        assert_eq!(answer.scope_coverage.unwrap().searched_files, 3);
        assert!(answer.results.iter().all(|r| r.is_derived));
    }
    let meta = SearchIndex::metadata_only(&reader).unwrap();
    let answer = search(
        &reader,
        &meta,
        &query(SearchMode::Auto, "auth"),
        None,
        false,
        &mut ScanBudget::default(),
    )
    .unwrap();
    assert_eq!(answer.mode_used, SearchMode::Metadata);
    assert_eq!(answer.route, ["metadata"]);
    assert!(
        reads
            .lock()
            .unwrap()
            .iter()
            .all(|r| r.end <= data.start || r.start >= data.end)
    );
    assert_eq!(fs::read(&archive).unwrap(), original);
    let gold = ArchiveReader::open(MemorySource(
        include_bytes!("../../../fixtures/basic-0.1.aiarc").to_vec(),
    ))
    .unwrap();
    assert!(matches!(
        load_sidecar(&gold, &path),
        Err(Error::Unsupported(_))
    ));
    let mut changed = published.clone();
    *changed.last_mut().unwrap() ^= 1;
    fs::write(&path, &changed).unwrap();
    assert!(matches!(
        load_sidecar(&reader, &path),
        Err(Error::Invalid(_))
    ));
    fs::write(&path, &published[..72]).unwrap();
    assert!(matches!(
        load_sidecar(&reader, &path),
        Err(Error::Invalid(_))
    ));
    #[cfg(unix)]
    {
        use std::os::unix::fs::{PermissionsExt, symlink};
        fs::write(&path, published).unwrap();
        let dir_link = work.join("link");
        symlink(&private, &dir_link).unwrap();
        assert!(load_sidecar(&reader, &dir_link.join("index.iaidx")).is_err());
        assert!(build_sidecar(&reader, &options, &dir_link.join("unpublished")).is_err());
        assert!(!private.join("unpublished").exists());
        let leaf_link = work.join("alias");
        symlink(&path, &leaf_link).unwrap();
        assert!(load_sidecar(&reader, &leaf_link).is_err());
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(matches!(
            load_sidecar(&reader, &path),
            Err(Error::Policy(_))
        ));
    }
}
#[test]
fn faulty_input_leaves_no_sidecar_and_failing_reads_are_charged() {
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let mut bytes = include_bytes!("../../../fixtures/basic-0.1.aiarc").to_vec();
    let data = ArchiveReader::open(MemorySource(bytes.clone()))
        .unwrap()
        .data_range();
    bytes[data.start as usize] ^= 1;
    let reader = ArchiveReader::open(MemorySource(bytes)).unwrap();
    let target = work.join("incomplete");
    assert!(
        build_sidecar(
            &reader,
            &IndexOptions {
                all: true,
                ..Default::default()
            },
            &target
        )
        .is_err()
    );
    assert!(fs::read_dir(work).unwrap().next().is_none());
    let mut q = query(SearchMode::Literal, "hello");
    q.filters.prefix = Some("docs".into());
    let mut budget = ScanBudget::default();
    assert!(
        search(
            &reader,
            &SearchIndex::metadata_only(&reader).unwrap(),
            &q,
            None,
            true,
            &mut budget
        )
        .is_err()
    );
    assert!(budget.scanned_bytes() > 0);
}

#[test]
fn overlapping_index_segments_report_one_hit_and_read_meter_can_veto_open() {
    use aiarc_intelligence::direct_search::load_sidecar_metered;
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let src = work.join("docs");
    fs::create_dir(&src).unwrap();
    let body = format!("{} needle {}", "a ".repeat(950), " b".repeat(1100));
    fs::write(src.join("text.md"), body).unwrap();
    let archive = work.join("basic.aiarc");
    pack_directory(&src, &archive, &PackOptions::default()).unwrap();
    let reader = ArchiveReader::open(MemorySource(fs::read(archive).unwrap())).unwrap();
    let path = private_index::create(&work).join("local.iaidx");
    let (size, coverage) = build_sidecar(
        &reader,
        &IndexOptions {
            all: true,
            ..Default::default()
        },
        &path,
    )
    .unwrap();
    assert!(coverage.segments >= 2);
    assert!(matches!(
        load_sidecar_metered(&reader, &path, |bytes| {
            assert_eq!(bytes, size as u64);
            Err(Error::Limit("test meter"))
        }),
        Err(Error::Limit(_))
    ));
    let index = load_sidecar(&reader, &path).unwrap();
    let q = SearchRequest {
        mode: SearchMode::Fulltext,
        query: "needle".into(),
        ..Default::default()
    };
    let answer = search(&reader, &index, &q, None, false, &mut ScanBudget::default()).unwrap();
    assert_eq!(answer.results.len(), 1);
    assert!(answer.scope_coverage.unwrap().complete);
    let normalized = SearchRequest {
        query: "NEEDLE".into(),
        ..q.clone()
    };
    let grouped = search(
        &reader,
        &index,
        &normalized,
        None,
        false,
        &mut ScanBudget::default(),
    )
    .unwrap();
    assert_eq!(grouped.results.len(), 1);
    assert!(
        grouped
            .warnings
            .contains(&"overlapping_normalized_evidence_grouped")
    );
    let q = SearchRequest {
        query: "NOT \"needle\" OR *".into(),
        ..q
    };
    let quoted = search(&reader, &index, &q, None, false, &mut ScanBudget::default()).unwrap();
    assert!(quoted.results.is_empty());
}

#[cfg(target_os = "macos")]
#[test]
fn darwin_rejects_extended_acls_on_plaintext_cache_and_its_publication_directory() {
    use std::{os::unix::fs::PermissionsExt, process::Command};
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().canonicalize().unwrap();
    let cache = root.join("private.iaidx");
    let reader = ArchiveReader::open(MemorySource(
        include_bytes!("../../../fixtures/basic-0.1.aiarc").to_vec(),
    ))
    .unwrap();
    let opts = IndexOptions {
        all: true,
        ..Default::default()
    };
    build_sidecar(&reader, &opts, &cache).unwrap();
    assert_eq!(
        fs::metadata(&cache).unwrap().permissions().mode() & 0o777,
        0o600
    );
    assert!(load_sidecar(&reader, &cache).is_ok());
    let grant = |path: &Path, rule: &str| {
        assert!(
            Command::new("/bin/chmod")
                .args(["+a", rule])
                .arg(path)
                .status()
                .unwrap()
                .success()
        )
    };
    grant(&cache, "everyone allow read");
    assert_eq!(
        fs::metadata(&cache).unwrap().permissions().mode() & 0o777,
        0o600
    );
    assert!(matches!(
        load_sidecar(&reader, &cache),
        Err(Error::Policy(_))
    ));
    let shared = root.join("inherited");
    fs::create_dir(&shared).unwrap();
    grant(&shared, "everyone allow read,file_inherit");
    let target = shared.join("secret.iaidx");
    assert!(matches!(
        build_sidecar(&reader, &opts, &target),
        Err(Error::Policy(_))
    ));
    assert!(fs::read_dir(&shared).unwrap().next().is_none());
}

#[test]
fn literal_byte_offsets_match_a_reference_for_every_utf8_cut_near_the_window() {
    let tmp = tempfile::tempdir().unwrap();
    let work = tmp.path().canonicalize().unwrap();
    let src = work.join("docs");
    fs::create_dir(&src).unwrap();
    let body = format!("{}abaaba猫😀あAba\r\n猫猫aba", " ".repeat(65530));
    fs::write(src.join("utf8.txt"), &body).unwrap();
    let path = work.join("archive.aiarc");
    pack_directory(&src, &path, &PackOptions::default()).unwrap();
    let reader = ArchiveReader::open(MemorySource(fs::read(path).unwrap())).unwrap();
    let index = SearchIndex::metadata_only(&reader).unwrap();
    // Exhaust every byte budget, including incomplete code points, on both sides of the window.
    for needle in ["aba", "猫", "猫😀", "猫猫", "aA", "ba猫", "\r\n猫"] {
        let mut q = query(SearchMode::Literal, needle);
        q.filters.prefix = Some("utf8.txt".into());
        for max in 65529..=body.len() + 1 {
            let mut budget =
                ScanBudget::new(max as u64, 1, Instant::now() + Duration::from_secs(5));
            let response = search(&reader, &index, &q, None, true, &mut budget).unwrap();
            let valid_end = body.floor_char_boundary(max.min(body.len()));
            let prefix = &body[..valid_end];
            let expected: Vec<_> = prefix
                .char_indices()
                .skip_while(|(pos, _)| *pos < 65527)
                .filter(|(pos, _)| prefix[*pos..].starts_with(needle))
                .map(|(pos, _)| pos as u64)
                .collect();
            let got: Vec<_> = response
                .results
                .iter()
                .map(|e| e.locator.as_ref().unwrap().start)
                .collect();
            assert_eq!(got, expected, "needle {needle}, budget {max}");
            assert!(budget.scanned_bytes() <= max as u64);
        }
    }
}
