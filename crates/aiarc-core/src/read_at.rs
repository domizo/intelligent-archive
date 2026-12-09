use crate::{ChunkRecord, Error, Result};

/// Implementations must bind reads to one object, read the entire buffer, and
/// report a detectable change. Callers never share an unprotected seek cursor.
pub trait ReadAt: Send + Sync {
    fn len(&self) -> Result<u64>;
    fn is_empty(&self) -> Result<bool> {
        Ok(self.len()? == 0)
    }
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()>;
    /// Check an operation's decode budget or deadline while the Reader holds its
    /// chunk-cache lock. A miss is charged before allocating or decoding, even
    /// when validation subsequently fails. This hook must not re-enter the Reader.
    fn before_chunk(&self, _chunk: &ChunkRecord, _cache_hit: bool) -> Result<()> {
        Ok(())
    }
    /// Sources with expensive round trips can opt into upcoming chunk hints.
    fn supports_prefetch(&self) -> bool {
        false
    }
    /// Optionally combine upcoming stored chunk reads. Each pair is (offset, length).
    fn prefetch_ranges(&self, _ranges: &[(u64, usize)]) -> Result<()> {
        Ok(())
    }
    fn check_identity(&self) -> Result<()> {
        Ok(())
    }
}

impl<R: ReadAt + ?Sized> ReadAt for &R {
    fn len(&self) -> Result<u64> {
        (**self).len()
    }

    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        (**self).read_exact_at(offset, buf)
    }

    fn before_chunk(&self, chunk: &ChunkRecord, cache_hit: bool) -> Result<()> {
        (**self).before_chunk(chunk, cache_hit)
    }

    fn supports_prefetch(&self) -> bool {
        (**self).supports_prefetch()
    }

    fn prefetch_ranges(&self, ranges: &[(u64, usize)]) -> Result<()> {
        (**self).prefetch_ranges(ranges)
    }

    fn check_identity(&self) -> Result<()> {
        (**self).check_identity()
    }
}

pub struct MemorySource(pub Vec<u8>);
impl ReadAt for MemorySource {
    fn len(&self) -> Result<u64> {
        Ok(self.0.len() as u64)
    }
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        let start = usize::try_from(offset).map_err(|_| Error::Invalid("read offset"))?;
        let end = start
            .checked_add(buf.len())
            .ok_or(Error::Invalid("read range"))?;
        buf.copy_from_slice(self.0.get(start..end).ok_or(Error::Invalid("short read"))?);
        Ok(())
    }
}
