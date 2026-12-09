use aiarc_core::{Error, MemorySource, ReadAt, Result, snapshot::SnapshotArchive};
use std::sync::atomic::{AtomicBool, Ordering};

const VECTOR: &[u8] = include_bytes!("../../../fixtures/snapshot-0.2.aiarc");
const SECOND_FRAME: usize = 481;

struct Meter<'a> {
    source: MemorySource,
    read_data: &'a AtomicBool,
}

impl ReadAt for Meter<'_> {
    fn len(&self) -> Result<u64> {
        self.source.len()
    }

    fn read_exact_at(&self, offset: u64, out: &mut [u8]) -> Result<()> {
        self.source.read_exact_at(offset, out)?;
        let end = offset + out.len() as u64;
        if !out.is_empty()
            && [160..166, 577..581]
                .iter()
                .any(|data| offset < data.end && data.start < end)
        {
            self.read_data.store(true, Ordering::Relaxed);
        }
        Ok(())
    }
}

#[test]
fn fixed_snapshot_opens_without_data_and_reads_selected_generation() {
    let read_data = AtomicBool::new(false);
    let snapshot = SnapshotArchive::open(Meter {
        source: MemorySource(VECTOR.to_vec()),
        read_data: &read_data,
    })
    .unwrap();
    assert_eq!(
        snapshot
            .history()
            .map(|info| (
                info.generation,
                info.committed_end,
                info.appended_data_bytes
            ))
            .collect::<Vec<_>>(),
        [(1, SECOND_FRAME as u64, 6), (2, VECTOR.len() as u64, 4)]
    );
    let first = snapshot.view(Some(1)).unwrap();
    let latest = snapshot.view(None).unwrap();
    assert!(first.stat("docs/b.txt").is_err());
    assert_eq!(latest.stat("docs/b.txt").unwrap().size, 4);
    assert!(!read_data.load(Ordering::Relaxed));
    assert_eq!(first.read_range("docs/a.txt", 0, 6).unwrap(), b"hello\n");
    assert_eq!(latest.read_range("docs/a.txt", 0, 6).unwrap(), b"hello\n");
    assert_eq!(latest.read_range("docs/b.txt", 0, 4).unwrap(), b"new\n");
    assert!(read_data.load(Ordering::Relaxed));
}

#[test]
fn fixed_snapshot_recovers_a_short_tail_and_rejects_a_bad_frame_length() {
    for end in [SECOND_FRAME + 7, VECTOR.len() - 1] {
        let snapshot = SnapshotArchive::open(MemorySource(VECTOR[..end].to_vec())).unwrap();
        assert_eq!(snapshot.history().len(), 1);
        assert_eq!(snapshot.committed_end(), SECOND_FRAME as u64);
        assert_eq!(snapshot.recovery_bytes(), (end - SECOND_FRAME) as u64);
    }

    let mut bad_length = VECTOR.to_vec();
    // An enlarged DATA length must not turn a committed frame into a recoverable tail.
    bad_length[SECOND_FRAME + 24] ^= 0x80;
    assert!(matches!(
        SnapshotArchive::open(MemorySource(bad_length)),
        Err(Error::Invalid(_))
    ));
}
