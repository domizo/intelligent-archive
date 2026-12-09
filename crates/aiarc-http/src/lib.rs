//! Bounded HTTP Range access to one remote object pinned by a strong ETag.
#![forbid(unsafe_code)]

mod transport;

use aiarc_core::{ReadAt, Result};
use serde::Serialize;
use std::collections::VecDeque;
use std::io;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};
use transport::{Identity, Transport};

const MAX_CACHE_BYTES: usize = 64 << 20;
const MAX_CACHE_ENTRIES: usize = 128;
const MAX_COALESCED_BYTES: usize = 1 << 20;
const MAX_HINTS: usize = 16;

#[derive(Clone)]
pub struct HttpOptions {
    /// Permit plain HTTP on a literal loopback address for local fixtures.
    pub allow_loopback: bool,
    /// Optional exact host allowlist, further restricting the single explicit URL.
    pub allowed_hosts: Vec<String>,
    pub max_transfer_bytes: u64,
    pub max_requests: u64,
    pub cache_bytes: usize,
    pub timeout: Duration,
    pub max_retries: u8,
}

impl Default for HttpOptions {
    fn default() -> Self {
        Self {
            allow_loopback: false,
            allowed_hosts: Vec::new(),
            max_transfer_bytes: 64 << 20,
            max_requests: 512,
            cache_bytes: 2 << 20,
            timeout: Duration::from_secs(10),
            max_retries: 1,
        }
    }
}

#[derive(Clone, Default, Debug, Serialize)]
pub struct HttpMetrics {
    /// Each HTTP attempt, including initial probe, identity checks and retries.
    pub requests: u64,
    pub range_requests: u64,
    /// HTTP body bytes consumed by the transport, including on unsuccessful attempts.
    pub bytes_received: u64,
    /// Demand reads served by the HTTP cache, excluding the Core's decoded cache.
    pub cache_hits: u64,
    pub cache_misses: u64,
    pub coalesced_requests: u64,
    pub coalesced_ranges: u64,
    pub retries: u64,
    pub failures: u64,
    pub request_time_us: u64,
    pub elapsed_us: u64,
}

struct CacheEntry {
    start: u64,
    bytes: Vec<u8>,
}

#[derive(Default)]
struct Cache {
    entries: VecDeque<CacheEntry>,
    bytes: usize,
}

impl Cache {
    fn position(&self, start: u64, end: u64) -> Option<usize> {
        self.entries.iter().rposition(|entry| {
            entry.start <= start && end - entry.start <= entry.bytes.len() as u64
        })
    }

    fn read(&mut self, start: u64, end: u64, buf: &mut [u8]) -> bool {
        let Some(index) = self.position(start, end) else {
            return false;
        };
        let entry = self.entries.remove(index).expect("position in cache");
        let offset = (start - entry.start) as usize;
        buf.copy_from_slice(&entry.bytes[offset..offset + buf.len()]);
        self.entries.push_back(entry);
        true
    }

    fn insert(&mut self, start: u64, bytes: Vec<u8>, capacity: usize) {
        debug_assert!(bytes.len() <= capacity && capacity <= MAX_CACHE_BYTES);
        while self.bytes + bytes.len() > capacity || self.entries.len() >= MAX_CACHE_ENTRIES {
            let entry = self.entries.pop_front().expect("nonempty cache");
            self.bytes -= entry.bytes.len();
        }
        self.bytes += bytes.len();
        self.entries.push_back(CacheEntry { start, bytes });
    }
}

#[derive(Default)]
struct State {
    cache: Cache,
    groups: Vec<RangeGroup>,
    metrics: HttpMetrics,
    stopped: bool,
}

struct RangeGroup {
    start: u64,
    first_len: usize,
    span: usize,
    count: u64,
}

impl State {
    fn check_live(&self) -> io::Result<()> {
        if self.stopped {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "remote archive session stopped",
            ));
        }
        Ok(())
    }

    fn has_budget(&self, options: &HttpOptions, bytes: u64) -> bool {
        self.metrics.requests < options.max_requests
            && bytes
                <= options
                    .max_transfer_bytes
                    .saturating_sub(self.metrics.bytes_received)
    }

    fn request<T>(
        &mut self,
        options: &HttpOptions,
        size: u64,
        mut issue: impl FnMut(&mut u64) -> io::Result<T>,
    ) -> io::Result<T> {
        self.check_live()?;
        for attempt in 0..=options.max_retries {
            if !self.has_budget(options, size) {
                return Err(io::Error::other(
                    "remote request or transfer budget exhausted",
                ));
            }
            self.metrics.retries += u64::from(attempt != 0);
            self.metrics.requests += 1;
            self.metrics.range_requests += 1;
            let started = Instant::now();
            let mut received = 0;
            let result = issue(&mut received);
            self.metrics.request_time_us =
                self.metrics.request_time_us.saturating_add(micros(started));
            self.metrics.bytes_received = self.metrics.bytes_received.saturating_add(received);
            match result {
                Ok(value) => return Ok(value),
                Err(error) => {
                    self.metrics.failures += 1;
                    let transient = matches!(
                        error.kind(),
                        io::ErrorKind::TimedOut
                            | io::ErrorKind::WouldBlock
                            | io::ErrorKind::ConnectionReset
                            | io::ErrorKind::ConnectionAborted
                            | io::ErrorKind::ConnectionRefused
                            | io::ErrorKind::Interrupted
                    );
                    if !transient || attempt == options.max_retries {
                        self.stopped = true;
                        self.cache = Cache::default();
                        return Err(error);
                    }
                }
            }
        }
        unreachable!("at least one HTTP attempt")
    }
}

fn micros(started: Instant) -> u64 {
    started.elapsed().as_micros().try_into().unwrap_or(u64::MAX)
}

struct Inner {
    transport: Transport,
    id: Identity,
    options: HttpOptions,
    started: Instant,
    // One active request per source, including its clones. This also makes quota
    // reservations and invalidation atomic with respect to cached reads.
    state: Mutex<State>,
}

/// Synchronous source for the Core reader. From an async executor, create,
/// read and drop the source on a blocking worker (e.g. Tokio's spawn_blocking).
/// Clones share one HTTP session, cache and transfer budget.
#[derive(Clone)]
pub struct HttpSource(Arc<Inner>);

impl HttpSource {
    pub fn open(url: &str, options: HttpOptions) -> io::Result<Self> {
        if options.max_transfer_bytes == 0
            || options.max_requests == 0
            || options.cache_bytes > MAX_CACHE_BYTES
            || options.max_retries > 3
            || options.timeout.is_zero()
            || options.timeout > Duration::from_secs(120)
        {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "invalid remote resource limits",
            ));
        }
        let started = Instant::now();
        let transport = Transport::new(
            url,
            options.allow_loopback,
            &options.allowed_hosts,
            options.timeout,
        )?;
        let mut state = State::default();
        let id = state.request(&options, 1, |received| transport.probe(received))?;
        Ok(Self(Arc::new(Inner {
            transport,
            id,
            options,
            started,
            state: Mutex::new(state),
        })))
    }

    fn state(&self) -> io::Result<MutexGuard<'_, State>> {
        self.0
            .state
            .lock()
            .map_err(|_| io::Error::other("remote archive state unavailable"))
    }

    pub fn metrics(&self) -> HttpMetrics {
        let mut metrics = self
            .0
            .state
            .lock()
            .unwrap_or_else(|poison| poison.into_inner())
            .metrics
            .clone();
        metrics.elapsed_us = micros(self.0.started);
        metrics
    }

    fn fetch(&self, state: &mut State, start: u64, buf: &mut [u8]) -> io::Result<()> {
        state.request(&self.0.options, buf.len() as u64, |received| {
            self.0.transport.fetch(&self.0.id, start, buf, received)
        })
    }

    fn checked_end(&self, start: u64, length: usize) -> io::Result<u64> {
        start
            .checked_add(length as u64)
            .filter(|end| *end <= self.0.id.len)
            .ok_or_else(|| {
                io::Error::new(io::ErrorKind::InvalidInput, "range outside remote archive")
            })
    }
}

impl ReadAt for HttpSource {
    fn len(&self) -> Result<u64> {
        self.state()?.check_live()?;
        Ok(self.0.id.len)
    }

    fn check_identity(&self) -> Result<()> {
        let mut state = self.state()?;
        self.fetch(&mut state, 0, &mut [0])?;
        Ok(())
    }

    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        let end = self.checked_end(offset, buf.len())?;
        let mut state = self.state()?;
        state.check_live()?;
        if buf.is_empty() {
            return Ok(());
        }
        if state.cache.read(offset, end, buf) {
            state.metrics.cache_hits += 1;
            return Ok(());
        }

        state.metrics.cache_misses += 1;
        let options = &self.0.options;
        if let Some(index) = state
            .groups
            .iter()
            .position(|group| group.start == offset && group.first_len == buf.len())
        {
            let group = state.groups.swap_remove(index);
            // A hint spends nothing unless its first chunk is actually needed.
            // If the larger request cannot fit, attempt just the requested bytes.
            if state.has_budget(options, group.span as u64) {
                let mut bytes = vec![0; group.span];
                self.fetch(&mut state, offset, &mut bytes)?;
                buf.copy_from_slice(&bytes[..buf.len()]);
                state.cache.insert(offset, bytes, options.cache_bytes);
                state.metrics.coalesced_requests += 1;
                state.metrics.coalesced_ranges += group.count;
                return Ok(());
            }
        }
        self.fetch(&mut state, offset, buf)?;
        if buf.len() <= options.cache_bytes {
            state
                .cache
                .insert(offset, buf.to_vec(), options.cache_bytes);
        }
        Ok(())
    }

    fn supports_prefetch(&self) -> bool {
        self.0.options.cache_bytes != 0
    }

    fn prefetch_ranges(&self, ranges: &[(u64, usize)]) -> Result<()> {
        let options = &self.0.options;
        let mut state = self.state()?;
        state.check_live()?;
        state.groups.clear();
        if options.cache_bytes == 0 {
            return Ok(());
        }
        // Only fetch bytes explicitly requested by the Core. In particular,
        // opening an archive or loading its SQLite index never prefetches DATA.
        let hints = &ranges[..ranges.len().min(MAX_HINTS)];
        let max_span = options.cache_bytes.min(MAX_COALESCED_BYTES);
        let mut i = 0;
        while i < hints.len() {
            let (start, length) = hints[i];
            let mut end = self.checked_end(start, length)?;
            i += 1;
            if length == 0 || length > max_span || state.cache.position(start, end).is_some() {
                continue;
            }
            let mut count = 1;
            while let Some(&(next, length)) = hints.get(i) {
                let next_end = self.checked_end(next, length)?;
                if next != end
                    || length == 0
                    || next_end - start > max_span as u64
                    || state.cache.position(next, next_end).is_some()
                {
                    break;
                }
                end = next_end;
                count += 1;
                i += 1;
            }
            let span = (end - start) as usize;
            if count > 1 {
                state.groups.push(RangeGroup {
                    start,
                    first_len: length,
                    span,
                    count,
                });
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cached_subranges_obey_byte_limit_and_recency() {
        let mut cache = Cache::default();
        cache.insert(10, vec![1, 2, 3], 5);
        cache.insert(20, vec![9, 8], 5);
        let mut buf = [0; 2];
        assert!(cache.read(11, 13, &mut buf));
        assert_eq!(buf, [2, 3]);
        cache.insert(100, vec![4, 5], 5);
        assert_eq!(cache.bytes, 5);
        assert!(cache.position(10, 13).is_some());
        assert!(cache.position(20, 22).is_none());
        assert!(cache.position(99, 101).is_none());
    }

    #[test]
    fn retry_charges_received_bytes_and_cannot_exceed_budget() {
        let options = HttpOptions {
            max_transfer_bytes: 5,
            ..HttpOptions::default()
        };
        let mut state = State::default();
        let error = state
            .request(&options, 4, |received| {
                *received = 3;
                Err::<(), _>(io::Error::from(io::ErrorKind::ConnectionReset))
            })
            .unwrap_err();
        assert!(error.to_string().contains("budget"));
        assert_eq!(state.metrics.requests, 1);
        assert_eq!(state.metrics.bytes_received, 3);
        assert_eq!(state.metrics.failures, 1);
        assert_eq!(state.metrics.retries, 0);
    }

    #[test]
    fn protocol_failure_latches_and_discards_old_cache() {
        let mut state = State::default();
        state.cache.insert(10, vec![1, 2], 8);
        let options = HttpOptions::default();
        state
            .request(&options, 1, |_| {
                Err::<(), _>(io::Error::from(io::ErrorKind::InvalidData))
            })
            .unwrap_err();
        assert_eq!(state.metrics.requests, 1);
        assert_eq!(state.cache.bytes, 0);
        assert!(state.request(&options, 1, |_| Ok(())).is_err());
        assert_eq!(state.metrics.requests, 1);
    }
}
