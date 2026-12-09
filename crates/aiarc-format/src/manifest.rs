use crate::{
    CODEC_ZSTD_DICTIONARY, ChunkRecord, Error, FileRecord, MAX_CHUNK, MAX_CHUNKS,
    MAX_DICTIONARY_CHUNK, MAX_FILES, MAX_LOGICAL, MAX_METADATA, MAX_REFS, Metadata, Result,
    Section, collision_key, validate_path,
};
use minicbor::{Decoder, Encoder, encode::Write};
use std::mem::size_of;

const WORKING_BYTES: usize = 512 << 20;

impl From<minicbor::decode::Error> for Error {
    fn from(_: minicbor::decode::Error) -> Self {
        Error::Invalid("CBOR field type, encoding or length")
    }
}

// Charge wire bytes, decoded fields and the largest concurrently live validation indices.
struct Budget(usize);
impl Budget {
    fn charge(&mut self, bytes: usize) -> Result<()> {
        self.0 = self
            .0
            .checked_sub(bytes)
            .ok_or(Error::Limit("metadata memory budget"))?;
        Ok(())
    }
    fn vector<T>(&mut self, count: usize) -> Result<Vec<T>> {
        self.charge(
            count
                .checked_mul(size_of::<T>())
                .ok_or(Error::Limit("allocation size"))?,
        )?;
        let mut v = Vec::new();
        v.try_reserve_exact(count)
            .map_err(|_| Error::Limit("allocation failed"))?;
        Ok(v)
    }
}

fn array_len(d: &mut Decoder) -> Result<usize> {
    let len = d.array()?.ok_or(Error::Invalid("indefinite array"))?;
    usize::try_from(len).map_err(|_| Error::Limit("array length"))
}
fn record(d: &mut Decoder, expected: usize) -> Result<()> {
    if array_len(d)? != expected {
        return Err(Error::Invalid("record arity"));
    }
    Ok(())
}
fn count(d: &mut Decoder, max: usize, min_wire: usize) -> Result<usize> {
    let n = array_len(d)?;
    if n > max {
        return Err(Error::Limit("record or reference count"));
    }
    if n > (d.input().len() - d.position()) / min_wire {
        return Err(Error::Invalid("declared count exceeds remaining bytes"));
    }
    Ok(n)
}
fn nullable<T>(d: &mut Decoder, f: impl FnOnce(&mut Decoder) -> Result<T>) -> Result<Option<T>> {
    if d.input().get(d.position()) == Some(&0xf6) {
        d.null()?;
        Ok(None)
    } else {
        f(d).map(Some)
    }
}
fn digest(d: &mut Decoder) -> Result<[u8; 32]> {
    d.bytes()?
        .try_into()
        .map_err(|_| Error::Invalid("digest length"))
}

fn decode_files(d: &mut Decoder, budget: &mut Budget) -> Result<Vec<FileRecord>> {
    let n = count(d, MAX_FILES, 10)?;
    let mut files: Vec<FileRecord> = budget.vector(n)?;
    let mut total_refs = 0;
    let mut logical = 0_u64;
    let mut keys = budget.vector::<String>(n)?;
    for i in 0..n {
        record(d, 9)?;
        let id = d.u64()?;
        let path = d.str()?;
        validate_path(path)?;
        if id != i as u64 + 1 || files.last().is_some_and(|f| f.path.as_str() >= path) {
            return Err(Error::Invalid("file ID or path ordering"));
        }
        if let Some((parent, _)) = path.rsplit_once('/') {
            let p = files
                .binary_search_by(|f| f.path.as_str().cmp(parent))
                .map_err(|_| Error::Invalid("missing parent"))?;
            if files[p].kind != 1 {
                return Err(Error::Invalid("parent is not a directory"));
            }
        }
        let kind = d.u8()?;
        if kind > 1 {
            return Err(Error::Unsupported("file kind"));
        }
        let size = d.u64()?;
        logical = logical
            .checked_add(size)
            .filter(|x| *x <= MAX_LOGICAL)
            .ok_or(Error::Limit("logical bytes"))?;
        let mode = nullable(d, |d| Ok(d.u16()?))?;
        let mtime_sec = nullable(d, |d| Ok(d.i64()?))?;
        let mtime_nsec = nullable(d, |d| Ok(d.u32()?))?;
        let content_digest = nullable(d, digest)?;
        if mode.is_some_and(|v| v > 0o777)
            || mtime_sec.is_some() != mtime_nsec.is_some()
            || mtime_nsec.is_some_and(|v| v >= 1_000_000_000)
        {
            return Err(Error::Invalid("file attributes"));
        }
        let nr = count(d, MAX_REFS - total_refs, 1)?;
        total_refs += nr;
        if (kind == 1 && (size != 0 || nr != 0 || content_digest.is_some()))
            || (kind == 0
                && (content_digest.is_none()
                    || (size == 0
                        && (nr != 0 || content_digest != Some(*blake3::hash(b"").as_bytes())))))
        {
            return Err(Error::Invalid("file or directory shape"));
        }
        let mut chunk_ids = budget.vector(nr)?;
        for _ in 0..nr {
            chunk_ids.push(d.u64()?);
        }
        let key = collision_key(path);
        budget.charge(path.len() + key.capacity())?;
        keys.push(key);
        files.push(FileRecord {
            id,
            path: path.into(),
            kind,
            size,
            mode,
            mtime_sec,
            mtime_nsec,
            content_digest,
            chunk_ids,
        });
    }
    keys.sort_unstable();
    if keys.windows(2).any(|p| p[0] == p[1]) {
        return Err(Error::Policy("case or normalization collision"));
    }
    Ok(files)
}
fn decode_chunks(
    d: &mut Decoder,
    budget: &mut Budget,
    start: u64,
    expected_length: Option<u64>,
    has_dictionary: bool,
) -> Result<Vec<ChunkRecord>> {
    let n = count(d, MAX_CHUNKS, 40)?;
    let mut chunks = budget.vector(n)?;
    let mut unique = budget.vector(n)?;
    let mut next = start;
    let mut dictionary_used = false;
    for i in 0..n {
        record(d, 6)?;
        let c = ChunkRecord {
            id: d.u64()?,
            digest: digest(d)?,
            raw_len: d.u32()?,
            stored_offset: d.u64()?,
            stored_len: d.u32()?,
            codec_id: d.u8()?,
        };
        if c.id != 1 + i as u64
            || c.stored_offset != next
            || !(1..=MAX_CHUNK).contains(&c.raw_len)
            || !(1..=c.raw_len).contains(&c.stored_len)
        {
            return Err(Error::Invalid("chunk ID, position or length"));
        }
        match c.codec_id {
            0 if c.stored_len != c.raw_len => return Err(Error::Invalid("raw stored length")),
            1 if c.stored_len >= c.raw_len => return Err(Error::Invalid("zstd stored length")),
            0 | 1 => {}
            CODEC_ZSTD_DICTIONARY if has_dictionary => {
                if c.raw_len > MAX_DICTIONARY_CHUNK || c.stored_len >= c.raw_len {
                    return Err(Error::Invalid("dictionary chunk length"));
                }
                dictionary_used = true;
            }
            _ => return Err(Error::Unsupported("chunk codec")),
        }
        next = next
            .checked_add(u64::from(c.stored_len))
            .ok_or(Error::Invalid("chunk end overflow"))?;
        unique.push((c.digest, c.raw_len));
        chunks.push(c);
    }
    if has_dictionary && !dictionary_used {
        return Err(Error::Invalid("unused Zstandard dictionary"));
    }
    if expected_length.is_some_and(|length| start.checked_add(length) != Some(next)) {
        return Err(Error::Invalid("DATA coverage"));
    }
    unique.sort_unstable();
    if unique.windows(2).any(|p| p[0] == p[1]) {
        return Err(Error::Invalid("duplicate chunk record"));
    }
    Ok(chunks)
}
fn validate_references(
    files: &[FileRecord],
    chunks: &[ChunkRecord],
    budget: &mut Budget,
) -> Result<()> {
    let mut used = budget.vector(chunks.len())?;
    used.resize(chunks.len(), false);
    for f in files {
        let mut size = 0_u64;
        for &id in &f.chunk_ids {
            let pos = id
                .checked_sub(1)
                .and_then(|n| usize::try_from(n).ok())
                .filter(|&i| i < chunks.len())
                .ok_or(Error::Invalid("chunk reference"))?;
            used[pos] = true;
            size = size
                .checked_add(u64::from(chunks[pos].raw_len))
                .ok_or(Error::Invalid("file size overflow"))?;
        }
        if size != f.size {
            return Err(Error::Invalid("file size"));
        }
    }
    if used.contains(&false) {
        return Err(Error::Invalid("unreferenced chunk"));
    }
    Ok(())
}
pub fn parse_metadata(bytes: &[u8], data: &Section, meta: &Section) -> Result<Metadata> {
    parse_metadata_with_budget(bytes, data, meta, WORKING_BYTES)
}

/// A lower working-set budget for clients such as Finder extensions.
pub fn parse_metadata_with_budget(
    bytes: &[u8],
    data: &Section,
    meta: &Section,
    working_bytes: usize,
) -> Result<Metadata> {
    parse_metadata_with_dictionary(bytes, data, meta, working_bytes, false)
}

/// Accept dictionary chunks only after the caller pairs the required header bit and section.
pub fn parse_metadata_with_dictionary(
    bytes: &[u8],
    data: &Section,
    meta: &Section,
    working_bytes: usize,
    has_dictionary: bool,
) -> Result<Metadata> {
    if bytes.len() as u64 > MAX_METADATA {
        return Err(Error::Limit("metadata bytes"));
    }
    if data.type_id != 1
        || meta.type_id != 2
        || meta.length != bytes.len() as u64
        || blake3::hash(bytes).as_bytes() != &meta.stored_digest
    {
        return Err(Error::Invalid("METADATA section, length or digest"));
    }
    decode_metadata(
        bytes,
        data.offset,
        Some(data.length),
        working_bytes,
        has_dictionary,
    )
}

pub(crate) fn decode_metadata(
    bytes: &[u8],
    data_start: u64,
    data_length: Option<u64>,
    working_bytes: usize,
    has_dictionary: bool,
) -> Result<Metadata> {
    let mut budget = Budget(
        working_bytes
            .min(WORKING_BYTES)
            .checked_sub(bytes.len())
            .ok_or(Error::Limit("metadata memory budget"))?,
    );
    let mut d = Decoder::new(bytes);
    record(&mut d, 3)?;
    if d.u64()? != 1 {
        return Err(Error::Unsupported("metadata schema version"));
    }
    let files = decode_files(&mut d, &mut budget)?;
    let chunks = decode_chunks(&mut d, &mut budget, data_start, data_length, has_dictionary)?;
    if d.position() != bytes.len() {
        return Err(Error::Invalid("trailing CBOR data"));
    }
    validate_references(&files, &chunks, &mut budget)?;
    let model = Metadata { files, chunks };
    // minicbor accepts some longer encodings. Compare canonical bytes incrementally,
    // without building a second copy of the complete encoded manifest.
    let mut expected = Compare(bytes);
    encode_to(&model, &mut expected).map_err(|_| Error::Invalid("noncanonical CBOR"))?;
    if !expected.0.is_empty() {
        return Err(Error::Invalid("noncanonical CBOR length"));
    }
    Ok(model)
}

struct Compare<'a>(&'a [u8]);
impl Write for Compare<'_> {
    type Error = ();
    fn write_all(&mut self, bytes: &[u8]) -> std::result::Result<(), ()> {
        self.0 = self.0.strip_prefix(bytes).ok_or(())?;
        Ok(())
    }
}
struct Bounded(Vec<u8>);
impl Write for Bounded {
    type Error = ();
    fn write_all(&mut self, bytes: &[u8]) -> std::result::Result<(), ()> {
        let len = self
            .0
            .len()
            .checked_add(bytes.len())
            .filter(|&n| n as u64 <= MAX_METADATA)
            .ok_or(())?;
        if self.0.capacity() < len {
            let cap = len
                .max(self.0.capacity().saturating_mul(2))
                .min(MAX_METADATA as usize);
            self.0
                .try_reserve_exact(cap - self.0.len())
                .map_err(|_| ())?;
        }
        self.0.extend_from_slice(bytes);
        Ok(())
    }
}
fn encode_to<W: Write>(
    m: &Metadata,
    w: W,
) -> std::result::Result<(), minicbor::encode::Error<W::Error>> {
    let mut e = Encoder::new(w);
    e.array(3)?.u8(1)?.array(m.files.len() as u64)?;
    for f in &m.files {
        e.array(9)?
            .u64(f.id)?
            .str(&f.path)?
            .u8(f.kind)?
            .u64(f.size)?
            .encode(f.mode)?
            .encode(f.mtime_sec)?
            .encode(f.mtime_nsec)?;
        match f.content_digest {
            Some(d) => e.bytes(&d)?,
            None => e.null()?,
        };
        e.array(f.chunk_ids.len() as u64)?;
        for &id in &f.chunk_ids {
            e.u64(id)?;
        }
    }
    e.array(m.chunks.len() as u64)?;
    for c in &m.chunks {
        e.array(6)?
            .u64(c.id)?
            .bytes(&c.digest)?
            .u32(c.raw_len)?
            .u64(c.stored_offset)?
            .u32(c.stored_len)?
            .u8(c.codec_id)?;
    }
    Ok(())
}
pub fn encode_metadata(m: &Metadata) -> Result<Vec<u8>> {
    let mut out = Bounded(Vec::new());
    encode_to(m, &mut out).map_err(|_| Error::Limit("encoded metadata budget"))?;
    Ok(out.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dictionary_codec_requires_opt_in_and_respects_chunk_bounds() {
        const BASIC: &[u8] = include_bytes!("../../../fixtures/basic-0.1.aiarc");
        let footer = crate::parse_footer(&BASIC[321..], BASIC.len() as u64).unwrap();
        let sections = crate::parse_directory(&BASIC[185..321], &footer).unwrap();
        let mut data = sections[0].clone();
        let mut metadata = sections[1].clone();
        let mut model = parse_metadata(&BASIC[70..185], &data, &metadata).unwrap();
        assert!(matches!(
            parse_metadata_with_dictionary(&BASIC[70..185], &data, &metadata, WORKING_BYTES, true),
            Err(Error::Invalid("unused Zstandard dictionary"))
        ));

        model.chunks[0].codec_id = CODEC_ZSTD_DICTIONARY;
        for (raw_len, stored_len, valid) in [
            (MAX_DICTIONARY_CHUNK, 5, true),
            (MAX_DICTIONARY_CHUNK + 1, 5, false),
            (6, 6, false),
        ] {
            model.chunks[0].raw_len = raw_len;
            model.chunks[0].stored_len = stored_len;
            model.files[1].size = u64::from(raw_len);
            data.length = u64::from(stored_len);
            metadata.offset = data.offset + data.length;
            let bytes = encode_metadata(&model).unwrap();
            metadata.length = bytes.len() as u64;
            metadata.stored_digest = *blake3::hash(&bytes).as_bytes();
            assert_eq!(
                parse_metadata_with_dictionary(&bytes, &data, &metadata, WORKING_BYTES, true)
                    .is_ok(),
                valid,
                "{raw_len}:{stored_len}"
            );
            assert!(matches!(
                parse_metadata(&bytes, &data, &metadata),
                Err(Error::Unsupported(_))
            ));
            assert!(matches!(
                crate::snapshot::parse_virtual_metadata(&bytes, &metadata.stored_digest),
                Err(Error::Unsupported(_))
            ));
        }
    }
}
