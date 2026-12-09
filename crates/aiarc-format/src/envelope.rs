use crate::{
    Error, MAX_ARCHIVE, MAX_METADATA, MAX_ZSTD_DICTIONARY, REQUIRED_ZSTD_DICTIONARY, Result,
    ZSTD_DICTIONARY,
};
use serde::Serialize;
use std::collections::HashSet;

pub const HEADER_LEN: usize = 64;
pub const FOOTER_LEN: usize = 96;
const MAX_DIRECTORY: u64 = 8 + 1024 * 64;
const MAGIC: &[u8; 8] = b"AIARC\r\n\x1a";
const TAIL: &[u8; 8] = b"AIARCFTR";

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Section {
    pub type_id: u32,
    pub flags: u32,
    pub offset: u64,
    pub length: u64,
    pub stored_digest: [u8; 32],
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Footer {
    pub dir_offset: u64,
    pub dir_len: u64,
    pub dir_digest: [u8; 32],
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct HeaderFeatures {
    pub required_flags: u64,
    pub optional_flags: u64,
}

fn field<const N: usize>(buf: &[u8], at: usize) -> Result<[u8; N]> {
    buf.get(at..)
        .and_then(|tail| tail.get(..N))
        .and_then(|b| b.try_into().ok())
        .ok_or(Error::Invalid("truncated field"))
}
fn u32_at(buf: &[u8], at: usize) -> Result<u32> {
    Ok(u32::from_le_bytes(field(buf, at)?))
}
fn u64_at(buf: &[u8], at: usize) -> Result<u64> {
    Ok(u64::from_le_bytes(field(buf, at)?))
}
fn common(buf: &[u8], magic: &[u8; 8], size: usize) -> Result<()> {
    if buf.len() != size || buf.get(..8) != Some(magic) {
        return Err(Error::Invalid("magic or fixed record size"));
    }
    if buf[8..12] != [0, 0, 1, 0] {
        return Err(Error::Unsupported("format version"));
    }
    if u32_at(buf, 12)? as usize != size {
        return Err(Error::Invalid("fixed record length"));
    }
    Ok(())
}
fn fixed<const N: usize>(magic: &[u8; 8]) -> [u8; N] {
    let mut b = [0; N];
    b[..8].copy_from_slice(magic);
    b[10] = 1;
    b[12..16].copy_from_slice(&(N as u32).to_le_bytes());
    b
}
pub fn encode_header() -> [u8; HEADER_LEN] {
    fixed(MAGIC)
}

pub fn encode_dictionary_header() -> [u8; HEADER_LEN] {
    let mut header = encode_header();
    header[16..24].copy_from_slice(&REQUIRED_ZSTD_DICTIONARY.to_le_bytes());
    header
}

fn parse_supported_header(b: &[u8], supported_required: u64) -> Result<HeaderFeatures> {
    common(b, MAGIC, HEADER_LEN)?;
    let required_flags = u64_at(b, 16)?;
    if required_flags & !supported_required != 0 {
        return Err(Error::Unsupported("required header flags"));
    }
    if b[32..] != [0; 32] {
        return Err(Error::Invalid("header reserved"));
    }
    Ok(HeaderFeatures {
        required_flags,
        optional_flags: u64_at(b, 24)?,
    })
}

/// Legacy 0.1 header parser for callers that support no required extensions.
pub fn parse_header(b: &[u8]) -> Result<u64> {
    Ok(parse_supported_header(b, 0)?.optional_flags)
}

/// Recognize supported required extensions, leaving section pairing to callers.
pub fn parse_header_features(b: &[u8]) -> Result<HeaderFeatures> {
    parse_supported_header(b, REQUIRED_ZSTD_DICTIONARY)
}

pub fn parse_footer(b: &[u8], archive_len: u64) -> Result<Footer> {
    common(b, TAIL, FOOTER_LEN)?;
    if archive_len > MAX_ARCHIVE {
        return Err(Error::Limit("archive length"));
    }
    let dir_offset = u64_at(b, 16)?;
    let dir_len = u64_at(b, 24)?;
    if u64_at(b, 32)? != archive_len
        || u64_at(b, 40)? != 1
        || b[80..] != [0; 16]
        || dir_offset < HEADER_LEN as u64
        || !(136..=MAX_DIRECTORY).contains(&dir_len)
        || dir_offset
            .checked_add(dir_len)
            .and_then(|n| n.checked_add(FOOTER_LEN as u64))
            != Some(archive_len)
    {
        return Err(Error::Invalid("footer bounds, generation or reserved"));
    }
    Ok(Footer {
        dir_offset,
        dir_len,
        dir_digest: field(b, 48)?,
    })
}
pub fn encode_footer(dir_offset: u64, dir: &[u8]) -> Result<[u8; FOOTER_LEN]> {
    let len = u64::try_from(dir.len()).map_err(|_| Error::Limit("directory length"))?;
    let total = dir_offset
        .checked_add(len)
        .and_then(|n| n.checked_add(FOOTER_LEN as u64))
        .ok_or(Error::Limit("archive length"))?;
    let mut b = fixed(TAIL);
    for (i, value) in [dir_offset, len, total, 1].into_iter().enumerate() {
        b[16 + i * 8..24 + i * 8].copy_from_slice(&value.to_le_bytes());
    }
    b[48..80].copy_from_slice(blake3::hash(dir).as_bytes());
    parse_footer(&b, total)?;
    Ok(b)
}

pub fn parse_directory(b: &[u8], footer: &Footer) -> Result<Vec<Section>> {
    if b.len() as u64 != footer.dir_len
        || b.len() as u64 > MAX_DIRECTORY
        || blake3::hash(b).as_bytes() != &footer.dir_digest
    {
        return Err(Error::Invalid("directory length or digest"));
    }
    let count = u32_at(b, 0)? as usize;
    if !(2..=1024).contains(&count) || u32_at(b, 4)? != 0 || 8 + count * 64 != b.len() {
        return Err(Error::Invalid("directory count or reserved"));
    }
    let mut sections = Vec::with_capacity(count);
    let mut types = HashSet::with_capacity(count);
    let mut next = HEADER_LEN as u64;
    for row in b[8..].as_chunks::<64>().0 {
        let section = Section {
            type_id: u32_at(row, 0)?,
            flags: u32_at(row, 4)?,
            offset: u64_at(row, 8)?,
            length: u64_at(row, 16)?,
            stored_digest: field(row, 24)?,
        };
        if !types.insert(section.type_id)
            || row[56..] != [0; 8]
            || section.offset != next
            || (section.length == 0 && section.type_id != 1)
        {
            return Err(Error::Invalid("section duplicate, reserved or range"));
        }
        next = next
            .checked_add(section.length)
            .ok_or(Error::Invalid("section end overflow"))?;
        match (section.type_id, section.flags) {
            (1, 3) if section.stored_digest != [0; 32] => {
                return Err(Error::Invalid("DATA section digest"));
            }
            (2, 1) if section.length > MAX_METADATA => return Err(Error::Limit("metadata bytes")),
            (ZSTD_DICTIONARY, 1) if section.length < 8 => {
                return Err(Error::Invalid("Zstandard dictionary length"));
            }
            (ZSTD_DICTIONARY, 1) if section.length > MAX_ZSTD_DICTIONARY as u64 => {
                return Err(Error::Limit("Zstandard dictionary bytes"));
            }
            (1, 3) | (2, 1) | (ZSTD_DICTIONARY, 1) => {}
            (1 | 2, _) => return Err(Error::Unsupported("known section flags")),
            // A legacy writer may have used 0x400 for an unknown optional section.
            (_, 0) => {}
            _ => return Err(Error::Unsupported("unknown mandatory section or flags")),
        }
        sections.push(section);
    }
    if next != footer.dir_offset || !types.contains(&1) || !types.contains(&2) {
        return Err(Error::Invalid(
            "directory coverage or missing required section",
        ));
    }
    Ok(sections)
}

pub fn encode_directory(sections: &[Section]) -> Result<Vec<u8>> {
    if !(2..=1024).contains(&sections.len()) {
        return Err(Error::Invalid("directory count"));
    }
    let mut b = Vec::with_capacity(8 + sections.len() * 64);
    b.extend((sections.len() as u32).to_le_bytes());
    b.extend([0; 4]);
    for s in sections {
        b.extend(s.type_id.to_le_bytes());
        b.extend(s.flags.to_le_bytes());
        b.extend(s.offset.to_le_bytes());
        b.extend(s.length.to_le_bytes());
        b.extend(s.stored_digest);
        b.extend([0; 8]);
    }
    Ok(b)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dictionary_header_requires_feature_aware_parser() {
        let legacy = encode_header();
        let mut header = encode_dictionary_header();
        assert_eq!(&header[..16], &legacy[..16]);
        assert_eq!(&header[24..], &legacy[24..]);
        assert!(matches!(parse_header(&header), Err(Error::Unsupported(_))));
        header[24..32].copy_from_slice(&8u64.to_le_bytes());
        assert_eq!(
            parse_header_features(&header).unwrap(),
            HeaderFeatures {
                required_flags: REQUIRED_ZSTD_DICTIONARY,
                optional_flags: 8,
            }
        );
        header[16] |= 2;
        assert!(matches!(
            parse_header_features(&header),
            Err(Error::Unsupported(_))
        ));
    }

    #[test]
    fn required_dictionary_has_size_limit_but_legacy_optional_type_is_preserved() {
        let mut sections = [
            Section {
                type_id: 1,
                flags: 3,
                offset: 64,
                length: 0,
                stored_digest: [0; 32],
            },
            Section {
                type_id: 2,
                flags: 1,
                offset: 64,
                length: 4,
                stored_digest: [0; 32],
            },
            Section {
                type_id: ZSTD_DICTIONARY,
                flags: 1,
                offset: 68,
                length: 8,
                stored_digest: [0; 32],
            },
        ];
        for (flags, length, valid) in [
            (1, 7, false),
            (1, 8, true),
            (1, MAX_ZSTD_DICTIONARY as u64, true),
            (1, MAX_ZSTD_DICTIONARY as u64 + 1, false),
            (0, 1, true),
            (3, 8, false),
        ] {
            sections[2].flags = flags;
            sections[2].length = length;
            let bytes = encode_directory(&sections).unwrap();
            let footer = Footer {
                dir_len: bytes.len() as u64,
                dir_offset: sections[2].offset + length,
                dir_digest: *blake3::hash(&bytes).as_bytes(),
            };
            assert_eq!(
                parse_directory(&bytes, &footer).is_ok(),
                valid,
                "{flags}:{length}"
            );
        }
    }
}
