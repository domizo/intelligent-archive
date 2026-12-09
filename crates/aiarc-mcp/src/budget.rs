use aiarc_core::{ChunkRecord, Error, LocalFile, ReadAt, Result};
use serde::Serialize;
use std::collections::BTreeSet;
use std::ops::Range;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering::Relaxed};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// A single operation has exclusive access to the archive's reader. Every
/// physical read, including original chunk decompression input, uses this meter.
pub(crate) struct Allowance {
    deadline: Instant,
    pub cancelled: Arc<AtomicBool>,
    remaining_bytes: usize,
    remaining_reads: usize,
    reads: Vec<Range<u64>>,
    sidecar_bytes: u64,
    raw_left: u64,
    chunks_decoded: usize,
    chunk_ids: BTreeSet<u64>,
    raw_decoded_bytes: u64,
    cache_hits: usize,
    pub logical_scan_bytes: u64,
    session: Arc<SessionLimits>,
}

impl Allowance {
    pub fn opening(session: Arc<SessionLimits>) -> Self {
        Self::tool(Instant::now() + Duration::from_secs(15), session)
    }

    pub fn tool(deadline: Instant, session: Arc<SessionLimits>) -> Self {
        Self {
            deadline,
            cancelled: Arc::default(),
            remaining_bytes: 8 << 20,
            remaining_reads: 256,
            reads: Vec::new(),
            sidecar_bytes: 0,
            raw_left: 8 << 20,
            chunks_decoded: 0,
            chunk_ids: BTreeSet::new(),
            raw_decoded_bytes: 0,
            cache_hits: 0,
            logical_scan_bytes: 0,
            session,
        }
    }

    pub fn permit_literal(&mut self) {
        self.raw_left = 64 << 20;
        self.remaining_bytes = 64 << 20;
        self.remaining_reads = 8192;
    }

    pub fn deadline(&self) -> Instant {
        self.deadline
    }

    // Local sidecar validation performs a bounded header and payload read on
    // its own pinned descriptor. Include both in opening and session totals.
    pub fn charge_sidecar(&mut self, length: u64) -> Result<()> {
        self.time_left()?;
        debit(&self.session.physical_left, length)?;
        self.sidecar_bytes = length;
        Ok(())
    }

    pub fn permit_index_load(&mut self) {
        self.remaining_bytes += aiarc_core::MAX_INTELLIGENCE_INDEX;
    }

    pub fn stats(&self, data: Range<u64>, index: Option<Range<u64>>) -> IoStats {
        let overlap = |range: &Range<u64>, section: &Range<u64>| {
            range
                .end
                .min(section.end)
                .saturating_sub(range.start.max(section.start))
        };
        IoStats {
            calls: self.reads.len() + if self.sidecar_bytes > 0 { 2 } else { 0 },
            sidecar_index_bytes: self.sidecar_bytes,
            chunks_decoded: self.chunks_decoded,
            unique_chunks_decoded: self.chunk_ids.len(),
            raw_decoded_bytes: self.raw_decoded_bytes,
            cache_hits: self.cache_hits,
            logical_scan_bytes: self.logical_scan_bytes,
            bytes: self.sidecar_bytes + self.reads.iter().map(|r| r.end - r.start).sum::<u64>(),
            original_data_bytes: self.reads.iter().map(|r| overlap(r, &data)).sum(),
            index_bytes: self.sidecar_bytes
                + index.map_or(0, |section| {
                    self.reads.iter().map(|r| overlap(r, &section)).sum()
                }),
        }
    }

    fn time_left(&self) -> Result<()> {
        if self.cancelled.load(Relaxed) {
            Err(Error::Policy("request cancelled"))
        } else if Instant::now() >= self.deadline {
            Err(Error::Limit("MCP operation timeout"))
        } else {
            Ok(())
        }
    }
}

#[derive(Serialize)]
pub(crate) struct IoStats {
    sidecar_index_bytes: u64,
    calls: usize,
    chunks_decoded: usize,
    unique_chunks_decoded: usize,
    raw_decoded_bytes: u64,
    cache_hits: usize,
    logical_scan_bytes: u64,
    bytes: u64,
    original_data_bytes: u64,
    index_bytes: u64,
}

pub(crate) struct SessionLimits {
    physical_left: AtomicU64,
    raw_left: AtomicU64,
    logical_left: AtomicU64,
}

pub(crate) fn operator_limit(name: &'static str, ceiling: u64) -> Result<u64> {
    let Some(value) = std::env::var_os(name) else {
        return Ok(ceiling);
    };
    value
        .to_str()
        .and_then(|value| value.parse::<u64>().ok())
        .filter(|n| (1..=ceiling).contains(n))
        .ok_or(Error::Policy("invalid operator-configured MCP limit"))
}

fn debit(counter: &AtomicU64, amount: u64) -> Result<()> {
    counter
        .try_update(Relaxed, Relaxed, |left| left.checked_sub(amount))
        .map(|_| ())
        .map_err(|_| Error::Limit("MCP cumulative resource budget"))
}

impl SessionLimits {
    pub fn configured() -> Result<Self> {
        Ok(Self {
            physical_left: operator_limit("AIARC_MCP_SESSION_IO_BYTES", 256 << 20)?.into(),
            raw_left: operator_limit("AIARC_MCP_SESSION_DECODE_BYTES", 256 << 20)?.into(),
            logical_left: operator_limit("AIARC_MCP_SESSION_SCAN_BYTES", 256 << 20)?.into(),
        })
    }

    /// Reserve before scanning so concurrent workers cannot spend the same bytes.
    pub fn reserve_scan(&self) -> Result<u64> {
        let previous = self
            .logical_left
            .try_update(Relaxed, Relaxed, |left| {
                (left > 0).then_some(left.saturating_sub(32 << 20))
            })
            .map_err(|_| Error::Limit("MCP cumulative scan budget"))?;
        Ok(previous.min(32 << 20))
    }

    pub fn settle_scan(&self, reserved: u64, used: u64) {
        self.logical_left
            .fetch_add(reserved.saturating_sub(used), Relaxed);
    }
}

pub(crate) struct Metered {
    pub invalidated: AtomicBool,
    pub file: LocalFile,
    pub allowance: Arc<Mutex<Allowance>>,
}

impl ReadAt for Metered {
    fn len(&self) -> Result<u64> {
        self.check_identity()?;
        self.file.len()
    }

    fn check_identity(&self) -> Result<()> {
        self.allowance
            .lock()
            .map_err(|_| Error::Policy("MCP meter unavailable"))?
            .time_left()?;
        if self.invalidated.load(Relaxed) {
            return Err(Error::Policy("opened archive has changed"));
        }
        let result = self.file.check_identity();
        if result.is_err() {
            self.invalidated.store(true, Relaxed);
        }
        result
    }

    fn before_chunk(&self, chunk: &ChunkRecord, cache_hit: bool) -> Result<()> {
        let mut meter = self
            .allowance
            .lock()
            .map_err(|_| Error::Policy("MCP meter unavailable"))?;
        meter.time_left()?;
        if cache_hit {
            meter.cache_hits += 1;
        } else {
            let raw = u64::from(chunk.raw_len);
            if raw > meter.raw_left {
                return Err(Error::Limit("MCP decoded byte budget"));
            }
            debit(&meter.session.raw_left, raw)?;
            meter.raw_left -= raw;
            meter.chunks_decoded += 1;
            meter.chunk_ids.insert(chunk.id);
            meter.raw_decoded_bytes += raw;
        }
        Ok(())
    }

    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        {
            let mut meter = self
                .allowance
                .lock()
                .map_err(|_| Error::Policy("MCP meter unavailable"))?;
            meter.time_left()?;
            if buf.len() > meter.remaining_bytes || meter.remaining_reads == 0 {
                return Err(Error::Limit("MCP physical I/O budget"));
            }
            debit(&meter.session.physical_left, buf.len() as u64)?;
            meter.remaining_bytes -= buf.len();
            meter.remaining_reads -= 1;
            let end = offset
                .checked_add(buf.len() as u64)
                .ok_or(Error::Limit("MCP read extent"))?;
            meter.reads.push(offset..end);
        }
        if let Err(error) = self.file.read_exact_at(offset, buf) {
            // Including a failed identity check inside the actual file read.
            self.invalidated.store(true, Relaxed);
            return Err(error);
        }
        self.check_identity()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    fn session() -> Arc<SessionLimits> {
        Arc::new(SessionLimits {
            physical_left: (256 << 20).into(),
            raw_left: (256 << 20).into(),
            logical_left: (256 << 20).into(),
        })
    }

    fn fixture(allowance: Allowance) -> Metered {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../fixtures/preview-1.aiarc");
        Metered {
            invalidated: AtomicBool::default(),
            file: LocalFile::open(&path).unwrap(),
            allowance: Arc::new(Mutex::new(allowance)),
        }
    }

    #[test]
    fn expires_before_reading_even_a_small_range() {
        let io = fixture(Allowance::tool(Instant::now(), session()));
        assert!(matches!(
            io.read_exact_at(0, &mut [0]),
            Err(Error::Limit(_))
        ));
        assert!(io.allowance.lock().unwrap().reads.is_empty());
    }

    #[test]
    fn request_bound_counts_every_physical_read() {
        let io = fixture(Allowance::tool(
            Instant::now() + Duration::from_secs(5),
            session(),
        ));
        for _ in 0..256 {
            io.read_exact_at(0, &mut [0]).unwrap();
        }
        assert!(matches!(
            io.read_exact_at(0, &mut [0]),
            Err(Error::Limit(_))
        ));
        let stats = io.allowance.lock().unwrap().stats(64..70, None);
        assert_eq!(
            (stats.calls, stats.bytes, stats.original_data_bytes),
            (256, 256, 0)
        );
    }

    #[test]
    fn simultaneous_workers_reserve_distinct_scan_budgets() {
        let limits = session();
        limits.logical_left.store(1234, Relaxed);
        let barrier = std::sync::Barrier::new(2);
        std::thread::scope(|scope| {
            let reserve = || {
                barrier.wait();
                limits.reserve_scan().unwrap_or(0)
            };
            let first = scope.spawn(reserve);
            let second = reserve();
            assert_eq!(first.join().unwrap() + second, 1234);
        });
        assert!(limits.reserve_scan().is_err());
        limits.settle_scan(1234, 900);
        assert_eq!(limits.reserve_scan().unwrap(), 334);
    }

    #[test]
    fn failed_reads_keep_the_charge_and_cached_chunks_still_check_cancellation() {
        let session = session();
        session.physical_left.store(5, Relaxed);
        session.raw_left.store(7, Relaxed);
        let io = fixture(Allowance::tool(
            Instant::now() + Duration::from_secs(3),
            session.clone(),
        ));
        let chunk = ChunkRecord {
            id: 1,
            digest: [0; 32],
            raw_len: 7,
            stored_offset: 0,
            stored_len: 5,
            codec_id: 1,
        };
        io.before_chunk(&chunk, false).unwrap();
        assert!(io.before_chunk(&chunk, false).is_err());
        assert!(io.read_exact_at(1 << 30, &mut [0; 5]).is_err());
        assert_eq!(session.physical_left.load(Relaxed), 0);
        assert_eq!(session.raw_left.load(Relaxed), 0);
        io.allowance.lock().unwrap().cancelled.store(true, Relaxed);
        assert!(io.before_chunk(&chunk, true).is_err());
    }
}
