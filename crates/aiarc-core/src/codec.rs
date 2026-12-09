//! Decode one format 0.1 chunk within its declared size and verify its digest.
use crate::{ChunkRecord, Error, Result};
use aiarc_format::{CODEC_ZSTD_DICTIONARY, MAX_CHUNK, MAX_DICTIONARY_CHUNK, MAX_ZSTD_DICTIONARY};
use std::num::NonZeroU32;
use zstd::zstd_safe::{
    DCtx, DDict, find_frame_compressed_size, get_dict_id_from_frame, get_frame_content_size,
};

/// The prepared dictionary owns its bytes and may be shared by independent decoders.
/// libzstd validates the entropy tables. A nonzero ID rules out its raw-content mode.
pub(crate) struct ZstdDictionary {
    prepared: DDict<'static>,
    id: NonZeroU32,
}

impl ZstdDictionary {
    pub(crate) fn new(bytes: &[u8]) -> Result<Self> {
        if !(8..=MAX_ZSTD_DICTIONARY).contains(&bytes.len()) {
            return Err(Error::Invalid("Zstandard dictionary length"));
        }
        let prepared = DDict::try_create(bytes).ok_or(Error::Invalid("Zstandard dictionary"))?;
        let id = prepared
            .get_dict_id()
            .ok_or(Error::Invalid("Zstandard dictionary ID"))?;
        Ok(Self { prepared, id })
    }
}

pub fn decode_chunk(stored: &[u8], chunk: &ChunkRecord) -> Result<Vec<u8>> {
    decode(stored, chunk, None)
}

pub(crate) fn decode_chunk_with_dictionary(
    stored: &[u8],
    chunk: &ChunkRecord,
    dictionary: &ZstdDictionary,
) -> Result<Vec<u8>> {
    decode(stored, chunk, Some(dictionary))
}

fn decode(
    stored: &[u8],
    chunk: &ChunkRecord,
    dictionary: Option<&ZstdDictionary>,
) -> Result<Vec<u8>> {
    let raw = chunk.raw_len as usize;
    if raw == 0
        || raw > MAX_CHUNK as usize
        || stored.is_empty()
        || stored.len() != chunk.stored_len as usize
        || stored.len() > raw
    {
        return Err(Error::Invalid("chunk length"));
    }
    let decoded = match chunk.codec_id {
        0 if stored.len() == raw => stored.to_vec(),
        0 => return Err(Error::Invalid("raw length")),
        1 => decode_frame(stored, raw, None)?,
        CODEC_ZSTD_DICTIONARY => {
            if chunk.raw_len > MAX_DICTIONARY_CHUNK {
                return Err(Error::Limit("dictionary chunk size"));
            }
            let dictionary = dictionary.ok_or(Error::Invalid("missing Zstandard dictionary"))?;
            decode_frame(stored, raw, Some(dictionary))?
        }
        _ => return Err(Error::Unsupported("chunk codec")),
    };
    if blake3::hash(&decoded).as_bytes() != &chunk.digest {
        return Err(Error::Invalid("chunk digest mismatch"));
    }
    Ok(decoded)
}

fn decode_frame(stored: &[u8], raw: usize, dictionary: Option<&ZstdDictionary>) -> Result<Vec<u8>> {
    if stored.len() >= raw {
        return Err(Error::Invalid("Zstandard stored length"));
    }
    if !stored.starts_with(&[0x28, 0xb5, 0x2f, 0xfd])
        || stored.len() < 6
        || get_dict_id_from_frame(stored) != dictionary.map(|d| d.id)
    {
        return Err(Error::Invalid("Zstandard header or dictionary"));
    }
    // RFC 8878 §3.1.1.1.2. A single-segment frame's window is its
    // content size, which is checked below. One-shot decoders can
    // bypass streaming window limits, so inspect the descriptor first.
    if stored[4] & 0x20 == 0 {
        let descriptor = stored[5];
        let base = 1_u64 << (10 + (descriptor >> 3));
        if base + (base / 8) * u64::from(descriptor & 7) > 8 << 20 {
            return Err(Error::Limit("Zstandard window exceeds 8 MiB"));
        }
    }
    let declared =
        get_frame_content_size(stored).map_err(|_| Error::Invalid("Zstandard header"))?;
    if declared.is_some_and(|n| n != raw as u64)
        || find_frame_compressed_size(stored) != Ok(stored.len())
    {
        return Err(Error::Invalid("Zstandard frame size or trailing data"));
    }
    let mut output = vec![0; raw];
    let mut context = DCtx::try_create().ok_or(Error::Limit("Zstandard decoder allocation"))?;
    let count = match dictionary {
        Some(d) => context.decompress_using_ddict(&mut output[..], stored, &d.prepared),
        None => context.decompress(&mut output[..], stored),
    }
    .map_err(|_| Error::Invalid("invalid or oversized Zstandard output"))?;
    if count != raw {
        return Err(Error::Invalid("Zstandard output length"));
    }
    Ok(output)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn raw_dictionary_and_header_without_entropy_tables_are_rejected() {
        assert!(ZstdDictionary::new(&[0x41; 4096]).is_err());
        let with_magic_and_id = [0x37, 0xa4, 0x30, 0xec, 0x44, 0x33, 0x22, 0x11];
        assert!(ZstdDictionary::new(&with_magic_and_id).is_err());
    }
}
