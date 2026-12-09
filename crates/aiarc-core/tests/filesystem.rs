use aiarc_core::{
    ArchiveReader, Error, ExtractPolicy, LocalFile, MemorySource, PackOptions, pack_directory,
    pack_selection_with_progress,
};
use std::{
    fs,
    path::{Path, PathBuf},
    sync::{Arc, Barrier, RwLock},
    thread,
    time::Duration,
};

// Some tests deliberately overlap extract calls. Other tests must not consume
// their permits from the process-wide limit while the test harness runs in parallel.
static EXTRACTION_TEST: RwLock<()> = RwLock::new(());

fn source(root: &Path) -> PathBuf {
    let path = root.join("source");
    fs::create_dir(&path).unwrap();
    fs::create_dir(path.join("nested")).unwrap();
    fs::create_dir(path.join("nested/empty")).unwrap();
    fs::write(path.join("nested/file"), b"preserve these bytes\0\xff").unwrap();
    fs::write(path.join("a"), b"").unwrap();
    path
}

fn pack(input: &Path, output: &Path) -> aiarc_core::Result<()> {
    pack_directory(input, output, &PackOptions::default())
}

#[test]
fn packs_selected_files_and_folders_into_one_archive() {
    let _guard = EXTRACTION_TEST.read().unwrap();
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let input = source(&work);
    let text = work.join("note.txt");
    fs::write(&text, b"preserve this text").unwrap();
    let archive = work.join("selection.aiarc");
    pack_selection_with_progress(
        &[input.join("nested"), text.clone()],
        &archive,
        &PackOptions::default(),
        true,
        &|_, _| Ok(()),
    )
    .unwrap();
    let reader = ArchiveReader::open(LocalFile::open(&archive).unwrap()).unwrap();
    reader.verify_full().unwrap();
    assert_eq!(
        reader
            .files()
            .iter()
            .map(|entry| entry.path.as_str())
            .collect::<Vec<_>>(),
        ["nested", "nested/empty", "nested/file", "note.txt"]
    );
    let output = work.join("restored");
    reader.extract(&[], &output).unwrap();
    assert!(output.join("nested/empty").is_dir());
    assert_eq!(
        fs::read(output.join("note.txt")).unwrap(),
        fs::read(text).unwrap()
    );
    assert_eq!(
        fs::read(output.join("nested/file")).unwrap(),
        fs::read(input.join("nested/file")).unwrap()
    );
}

#[test]
fn selected_roots_reject_overlap_collisions_and_unsafe_outputs() {
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let input = source(&work);
    let text = work.join("flat.txt");
    fs::write(&text, b"existing").unwrap();
    fs::write(input.join("FLAT.TXT"), b"different path").unwrap();
    let archive = work.join("selection.aiarc");
    let pack = |inputs: &[PathBuf], output: &Path| {
        pack_selection_with_progress(inputs, output, &PackOptions::default(), false, &|_, _| {
            Ok(())
        })
    };

    assert!(matches!(
        pack(&[input.clone(), input.join("nested/file")], &archive),
        Err(Error::Policy("selected input trees overlap"))
    ));
    assert!(matches!(
        pack(&[text.clone(), input.join("FLAT.TXT")], &archive),
        Err(Error::Policy("portable path collision"))
    ));
    assert!(matches!(
        pack(
            &[input.clone(), text.clone()],
            &input.join("nested/new.aiarc")
        ),
        Err(Error::Policy("output is inside input tree"))
    ));
    assert!(matches!(
        pack(&[input.clone(), text.clone()], &text),
        Err(Error::Policy("output already exists"))
    ));
    assert!(!archive.exists());
    assert!(!input.join("nested/new.aiarc").exists());
    assert_eq!(fs::read(text).unwrap(), b"existing");
    assert_eq!(fs::read_dir(&work).unwrap().count(), 2);
}

#[test]
fn nested_selection_and_existing_output() {
    let _guard = EXTRACTION_TEST.read().unwrap();
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let input = source(&work);
    let archive = work.join("archive");
    pack(&input, &archive).unwrap();
    let reader = ArchiveReader::open(LocalFile::open(&archive).unwrap()).unwrap();
    let output = work.join("out");
    reader.extract(&["nested".into()], &output).unwrap();
    assert!(output.join("nested/empty").is_dir());
    assert!(!output.join("a").exists());
    assert_eq!(
        fs::read(input.join("nested/file")).unwrap(),
        fs::read(output.join("nested/file")).unwrap()
    );
    fs::write(output.join("nested/file"), b"retain existing").unwrap();
    assert!(matches!(
        reader.extract(&[], &output),
        Err(Error::Policy(_))
    ));
    assert_eq!(
        fs::read(output.join("nested/file")).unwrap(),
        b"retain existing"
    );
    let single = work.join("single");
    reader
        .extract(&["nested/file".into(), "nested/file".into()], &single)
        .unwrap();
    assert!(single.join("nested/file").is_file());
    assert!(!single.join("nested/empty").exists());
    let absent = work.join("absent");
    assert!(reader.extract(&["missing".into()], &absent).is_err());
    assert!(!absent.exists());
}

#[test]
fn rejects_unsafe_resources_and_preserves_previous_outputs() {
    let _guard = EXTRACTION_TEST.read().unwrap();
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let input = source(&work);
    let archive = work.join("archive");
    let in_tree = input.join("nested/archive");
    assert!(matches!(pack(&input, &in_tree), Err(Error::Policy(_))));
    assert!(!in_tree.exists());
    pack(&input, &archive).unwrap();
    let bytes = fs::read(&archive).unwrap();
    assert!(matches!(pack(&input, &archive), Err(Error::Policy(_))));
    assert_eq!(bytes, fs::read(&archive).unwrap());
    let reader = ArchiveReader::open(MemorySource(bytes)).unwrap();
    let output = work.join("out");
    for policy in [
        ExtractPolicy {
            max_bytes: 2,
            ..Default::default()
        },
        ExtractPolicy {
            max_entries: 1,
            ..Default::default()
        },
        ExtractPolicy {
            timeout: Duration::ZERO,
            ..Default::default()
        },
    ] {
        assert!(matches!(
            reader.extract_with_policy(&[], &output, &policy),
            Err(Error::Limit(_))
        ));
        assert!(!output.exists());
    }
}

#[test]
fn racing_pack_has_one_winner_and_no_temporary_artifacts() {
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let src = source(&work);
    let archive = work.join("archive");
    let barrier = Arc::new(Barrier::new(2));
    thread::scope(|scope| {
        let jobs: Vec<_> = (0..2)
            .map(|_| {
                scope.spawn(|| {
                    barrier.wait();
                    pack(&src, &archive)
                })
            })
            .collect();
        let outcomes: Vec<_> = jobs.into_iter().map(|t| t.join().unwrap()).collect();
        assert_eq!(outcomes.iter().filter(|r| r.is_ok()).count(), 1);
        assert_eq!(
            outcomes
                .iter()
                .filter(|r| matches!(r, Err(Error::Policy(_))))
                .count(),
            1
        );
    });
    assert_eq!(fs::read_dir(&work).unwrap().count(), 2);
    let reader = ArchiveReader::open(LocalFile::open(&archive).unwrap()).unwrap();
    reader.verify_full().unwrap();
}

#[test]
fn corrupt_payload_fails_before_extraction_publication() {
    let _guard = EXTRACTION_TEST.read().unwrap();
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let input = source(&work);
    let archive = work.join("archive");
    pack(&input, &archive).unwrap();
    let mut bytes = fs::read(archive).unwrap();
    bytes[64] ^= 1;
    let reader = ArchiveReader::open(MemorySource(bytes)).unwrap();
    let output = work.join("out");
    assert!(reader.extract(&[], &output).is_err());
    assert!(!output.exists());
    assert_eq!(fs::read_dir(work).unwrap().count(), 2);
}

#[cfg(unix)]
#[test]
fn links_and_special_inputs_are_refused() {
    let _guard = EXTRACTION_TEST.read().unwrap();
    use std::os::unix::fs::symlink;
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let input = source(&work);
    let archive = work.join("archive");
    symlink(&input, work.join("input-link")).unwrap();
    assert!(matches!(
        pack(&work.join("input-link"), &archive),
        Err(Error::Policy(_))
    ));
    assert!(matches!(
        pack(&work.join("input-link/nested"), &archive),
        Err(Error::Policy(_))
    ));
    assert!(matches!(
        pack_selection_with_progress(
            &[work.join("input-link"), input.join("a")],
            &archive,
            &PackOptions::default(),
            false,
            &|_, _| Ok(())
        ),
        Err(Error::Policy(_))
    ));
    let outside = work.join("outside");
    fs::create_dir(&outside).unwrap();
    fs::write(outside.join("keep"), b"sentinel").unwrap();
    symlink(&outside, input.join("link")).unwrap();
    assert!(matches!(pack(&input, &archive), Err(Error::Policy(_))));
    assert!(!archive.exists());
    fs::remove_file(input.join("link")).unwrap();
    let fifo = input.join("pipe");
    assert!(
        std::process::Command::new("mkfifo")
            .arg(&fifo)
            .status()
            .unwrap()
            .success()
    );
    assert!(matches!(pack(&input, &archive), Err(Error::Policy(_))));
    fs::remove_file(fifo).unwrap();
    pack(&input, &archive).unwrap();
    symlink(&outside, work.join("out-link")).unwrap();
    let reader = ArchiveReader::open(LocalFile::open(&archive).unwrap()).unwrap();
    assert!(matches!(
        reader.extract(&[], &work.join("out-link/new")),
        Err(Error::Policy(_))
    ));
    assert!(matches!(
        reader.extract(&[], &work.join("out-link")),
        Err(Error::Policy(_))
    ));
    assert_eq!(fs::read(outside.join("keep")).unwrap(), b"sentinel");
    assert_eq!(fs::read_dir(outside).unwrap().count(), 1);
}

#[cfg(target_os = "macos")]
#[test]
fn selected_members_need_only_search_access_to_their_parent() {
    use std::os::unix::fs::PermissionsExt;

    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap().join("search-only");
    fs::create_dir(&work).unwrap();
    let directory = source(&work);
    let text = work.join("note.txt");
    fs::write(&text, b"read the selected file").unwrap();
    let destination = work.join("destination");
    fs::create_dir(&destination).unwrap();
    fs::set_permissions(&work, fs::Permissions::from_mode(0o111)).unwrap();
    let archive = destination.join("selection.aiarc");
    let result = pack_selection_with_progress(
        &[directory, text],
        &archive,
        &PackOptions::default(),
        false,
        &|_, _| Ok(()),
    );
    fs::set_permissions(&work, fs::Permissions::from_mode(0o755)).unwrap();
    result.unwrap();
    let reader = ArchiveReader::open(LocalFile::open(&archive).unwrap()).unwrap();
    reader.verify_full().unwrap();
    assert_eq!(reader.stat("note.txt").unwrap().size, 22);
    assert_eq!(reader.stat("source/nested/file").unwrap().size, 22);
}

#[cfg(target_os = "macos")]
#[test]
fn small_file_selection_preserves_ancestor_times_and_safe_modes() {
    use std::os::unix::fs::PermissionsExt;
    use std::time::UNIX_EPOCH;

    let _guard = EXTRACTION_TEST.write().unwrap();
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let input = source(&work);
    let branch = "nested/selected/leaf";
    fs::create_dir_all(input.join(branch)).unwrap();
    for index in 0u32..64 {
        fs::write(
            input.join(branch).join(index.to_string()),
            index.to_be_bytes(),
        )
        .unwrap();
    }
    // Set attributes after populating the tree. Distinct modes and mtimes reveal
    // both omitted ancestor restoration and child creation after restoration.
    let attributes = [
        ("nested", 0o775, 0o755, 946_684_800),
        ("nested/selected", 0o750, 0o750, 946_684_810),
        (branch, 0o700, 0o700, 946_684_820),
        ("nested/selected/leaf/0", 0o660, 0o640, 946_684_830),
    ];
    for (path, mode, _, seconds) in attributes {
        let path = input.join(path);
        fs::set_permissions(&path, fs::Permissions::from_mode(mode)).unwrap();
        fs::File::open(path)
            .unwrap()
            .set_modified(UNIX_EPOCH + Duration::from_secs(seconds))
            .unwrap();
    }

    let archive = work.join("archive");
    pack(&input, &archive).unwrap();
    let reader = ArchiveReader::open(LocalFile::open(&archive).unwrap()).unwrap();
    let output = work.join("out");
    let warnings = reader.extract(&[branch.into()], &output).unwrap();
    assert!(
        warnings
            .iter()
            .any(|message| message == "permissions restricted by the local extraction policy")
    );
    for (path, _, safe_mode, seconds) in attributes {
        let meta = fs::metadata(output.join(path)).unwrap();
        assert_eq!(meta.permissions().mode() & 0o777, safe_mode, "{path}");
        assert_eq!(
            meta.modified().unwrap(),
            UNIX_EPOCH + Duration::from_secs(seconds),
            "{path}"
        );
    }
    assert_eq!(fs::read_dir(output.join(branch)).unwrap().count(), 64);
    for index in 0u32..64 {
        assert_eq!(
            fs::read(output.join(branch).join(index.to_string())).unwrap(),
            index.to_be_bytes()
        );
    }
    for omitted in ["a", "nested/file", "nested/empty"] {
        assert!(!output.join(omitted).exists(), "{omitted}");
    }

    // In sorted manifest order these members exercise a spawned worker and
    // the caller respectively. Either failure must discard the whole batch.
    let retry_parent = work.join("retry");
    fs::create_dir(&retry_parent).unwrap();
    for name in ["22", "63"] {
        let member = reader.stat(&format!("{branch}/{name}")).unwrap();
        let chunk = &reader.chunks()[member.chunk_ids[0] as usize - 1];
        let mut damaged = fs::read(&archive).unwrap();
        damaged[chunk.stored_offset as usize] ^= 1;
        let damaged = ArchiveReader::open(MemorySource(damaged)).unwrap();
        assert!(matches!(
            damaged.extract(&[branch.into()], &retry_parent.join("out")),
            Err(Error::Invalid("chunk digest mismatch"))
        ));
        assert_eq!(fs::read_dir(&retry_parent).unwrap().count(), 0);
    }
}

#[cfg(target_os = "macos")]
#[test]
fn competing_extract_after_staging_keeps_the_winner() {
    use aiarc_core::{ReadAt, Result};

    struct CompetingSource<'a> {
        source: LocalFile,
        first_payload: u64,
        competitor: &'a ArchiveReader<LocalFile>,
        output: &'a Path,
    }
    impl ReadAt for CompetingSource<'_> {
        fn len(&self) -> Result<u64> {
            self.source.len()
        }
        fn check_identity(&self) -> Result<()> {
            self.source.check_identity()
        }
        fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
            if offset == self.first_payload {
                // At the first content read, the first extractor has already
                // opened its staging file. Publish the competing selection now.
                self.competitor
                    .extract(&["winner".into()], self.output)
                    .unwrap();
            }
            self.source.read_exact_at(offset, buf)
        }
    }

    let _guard = EXTRACTION_TEST.write().unwrap();
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let input = work.join("source");
    fs::create_dir(&input).unwrap();
    fs::write(input.join("first"), b"first").unwrap();
    fs::write(input.join("winner"), b"keep these bytes").unwrap();
    let archive = work.join("archive");
    pack(&input, &archive).unwrap();
    let destinations = work.join("destinations");
    fs::create_dir(&destinations).unwrap();
    let output = destinations.join("out");
    let competitor = ArchiveReader::open(LocalFile::open(&archive).unwrap()).unwrap();
    let first = ArchiveReader::open(CompetingSource {
        source: LocalFile::open(&archive).unwrap(),
        first_payload: competitor.chunks()[0].stored_offset,
        competitor: &competitor,
        output: &output,
    })
    .unwrap();
    assert!(matches!(
        first.extract(&["first".into()], &output),
        Err(Error::Policy("output already exists"))
    ));
    assert_eq!(
        fs::read(output.join("winner")).unwrap(),
        b"keep these bytes"
    );
    assert_eq!(fs::read_dir(&output).unwrap().count(), 1);
    assert_eq!(fs::read_dir(&destinations).unwrap().count(), 1);
}

#[cfg(windows)]
#[test]
fn windows_junction_is_refused() {
    use std::process::Command;
    let temp = tempfile::tempdir().unwrap();
    let work = temp.path().canonicalize().unwrap();
    let input = source(&work);
    let outside = work.join("outside");
    fs::create_dir(&outside).unwrap();
    // This test uses fixed names in a new working directory. Junction creation
    // does not need the elevation or Developer Mode required for Windows symlinks.
    let result = Command::new("cmd")
        .current_dir(&work)
        .args(["/d", "/c", "mklink", "/j", "source\\junction", "outside"])
        .output()
        .unwrap();
    assert!(result.status.success(), "could not create test junction");
    assert!(matches!(
        pack(&input, &work.join("archive")),
        Err(Error::Policy(_))
    ));
    assert!(!work.join("archive").exists());
}
