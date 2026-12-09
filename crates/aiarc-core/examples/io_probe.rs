//! Instrument a fresh local Reader for a single range, then repeat it with a warm chunk cache.
use aiarc_core::{ArchiveReader, Error, LocalFile, ReadAt, Result};
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::Instant;

type Trace = Arc<Mutex<Vec<(u64, usize)>>>;
struct Meter {
    file: LocalFile,
    trace: Trace,
}
impl ReadAt for Meter {
    fn len(&self) -> Result<u64> {
        self.file.len()
    }
    fn check_identity(&self) -> Result<()> {
        self.file.check_identity()
    }
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        self.file.read_exact_at(offset, buf)?;
        self.trace
            .lock()
            .map_err(|_| Error::Policy("trace unavailable"))?
            .push((offset, buf.len()));
        Ok(())
    }
}

fn main() -> std::result::Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [archive, path, start, length] = args.as_slice() else {
        return Err("usage: io_probe ARCHIVE PATH OFFSET LENGTH".into());
    };
    let (start, length) = (start.parse()?, length.parse()?);
    let trace = Trace::default();
    let reader = ArchiveReader::open(Meter {
        file: LocalFile::open(Path::new(archive))?,
        trace: trace.clone(),
    })?;
    let open = std::mem::take(&mut *trace.lock().unwrap());
    let open_bytes: usize = open.iter().map(|&(_, n)| n).sum();
    for &(off, n) in &open {
        if reader.chunks().iter().any(|c| {
            off < c.stored_offset + u64::from(c.stored_len) && off + n as u64 > c.stored_offset
        }) {
            return Err("open read chunk data".into());
        }
    }
    reader.list(None, None, 1000)?;
    if !trace.lock().unwrap().is_empty() {
        return Err("list issued read_exact_at".into());
    }
    let begin = Instant::now();
    let initial = reader.read_range(path, start, length)?;
    let initial_us = begin.elapsed().as_micros();
    let reads = std::mem::take(&mut *trace.lock().unwrap());
    let mut stored = 0;
    let mut raw = 0;
    for (offset, len) in &reads {
        let c = reader
            .chunks()
            .iter()
            .find(|c| c.stored_offset == *offset && c.stored_len as usize == *len)
            .ok_or("read outside a complete chunk")?;
        stored += u64::from(c.stored_len);
        raw += u64::from(c.raw_len);
    }
    let begin = Instant::now();
    if initial != reader.read_range(path, start, length)? {
        return Err("warm range disagrees".into());
    }
    let warm_us = begin.elapsed().as_micros();
    let warm_bytes: usize = trace.lock().unwrap().iter().map(|&(_, n)| n).sum();
    println!(
        "{open_bytes} {} {stored} {raw} {warm_bytes} {initial_us} {warm_us} {}",
        reads.len(),
        blake3::hash(&initial).to_hex()
    );
    Ok(())
}
