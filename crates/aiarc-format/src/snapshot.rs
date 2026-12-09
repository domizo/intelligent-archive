//! Wire envelope for the append-only Basic 0.2 snapshot profile.
use crate::{Error, HEADER_LEN, MAX_ARCHIVE, MAX_CHUNKS, Metadata, Result, manifest};

pub const FRAME_RECORD_LEN: usize = 96;
pub const MAX_GENERATIONS: u64 = 256;
pub const MAX_FRAME_INDEX_BYTES: u64 = 16 << 20;
pub const MAX_CHAIN_INDEX_BYTES: u64 = 64 << 20;

const ARCHIVE_TAG: &[u8; 12] = b"AIARC\r\n\x1a\0\0\x02\0";
const FRAME_TAG: &[u8; 8] = b"AIARCG02";
const DIRECTORY_TAG: &[u8; 8] = b"AIARCD02";
const COMMIT_TAG: &[u8; 8] = b"AIARCF02";
const FRAME_FIELDS_LEN: usize = 80;

type Record = [u8; FRAME_RECORD_LEN];

fn word(bytes: &Record, offset: usize) -> u64 {
    u64::from_le_bytes(field(bytes, offset))
}

fn field<const N: usize>(bytes: &Record, offset: usize) -> [u8; N] {
    bytes[offset..offset + N]
        .try_into()
        .expect("fixed wire field")
}

fn put_word(bytes: &mut Record, offset: usize, value: u64) {
    bytes[offset..offset + 8].copy_from_slice(&value.to_le_bytes());
}

pub fn is_snapshot_header(bytes: &[u8; HEADER_LEN]) -> bool {
    bytes.starts_with(ARCHIVE_TAG)
}

pub fn encode_snapshot_header() -> [u8; HEADER_LEN] {
    let mut bytes = [0; HEADER_LEN];
    bytes[..12].copy_from_slice(ARCHIVE_TAG);
    bytes[12..16].copy_from_slice(&(HEADER_LEN as u32).to_le_bytes());
    bytes
}

pub fn parse_snapshot_header(bytes: &[u8; HEADER_LEN]) -> Result<()> {
    if !is_snapshot_header(bytes) {
        return Err(Error::Unsupported("snapshot format version"));
    }
    if bytes != &encode_snapshot_header() {
        return Err(Error::Invalid(
            "snapshot header length, flags or reserved fields",
        ));
    }
    Ok(())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FrameHeader {
    pub generation: u64,
    pub parent_footer_offset: u64,
    pub data_len: u64,
    pub metadata_len: u64,
    pub map_count: u64,
    pub parent_footer_digest: [u8; 32],
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FrameLayout {
    pub start: u64,
    pub data_start: u64,
    pub metadata_start: u64,
    pub map_start: u64,
    pub directory_start: u64,
    pub footer_start: u64,
    pub end: u64,
}

impl FrameHeader {
    pub fn encode(&self) -> Record {
        let mut bytes = [0; FRAME_RECORD_LEN];
        bytes[..8].copy_from_slice(FRAME_TAG);
        for (index, value) in [
            self.generation,
            self.parent_footer_offset,
            self.data_len,
            self.metadata_len,
            self.map_count,
        ]
        .into_iter()
        .enumerate()
        {
            put_word(&mut bytes, 8 + index * 8, value);
        }
        bytes[48..80].copy_from_slice(&self.parent_footer_digest);
        let digest = blake3::hash(&bytes[..FRAME_FIELDS_LEN]);
        bytes[FRAME_FIELDS_LEN..].copy_from_slice(&digest.as_bytes()[..16]);
        bytes
    }

    pub fn parse(bytes: &Record) -> Result<Self> {
        let digest = blake3::hash(&bytes[..FRAME_FIELDS_LEN]);
        if !bytes.starts_with(FRAME_TAG) || bytes[FRAME_FIELDS_LEN..] != digest.as_bytes()[..16] {
            return Err(Error::Invalid("snapshot frame magic or header checksum"));
        }
        Ok(Self {
            generation: word(bytes, 8),
            parent_footer_offset: word(bytes, 16),
            data_len: word(bytes, 24),
            metadata_len: word(bytes, 32),
            map_count: word(bytes, 40),
            parent_footer_digest: field(bytes, 48),
        })
    }

    pub fn layout(&self, start: u64) -> Result<FrameLayout> {
        if self.generation == 0
            || start < HEADER_LEN as u64
            || (self.generation == 1
                && (start != HEADER_LEN as u64
                    || self.parent_footer_offset != 0
                    || self.parent_footer_digest != [0; 32]))
            || (self.generation > 1
                && self
                    .parent_footer_offset
                    .checked_add(FRAME_RECORD_LEN as u64)
                    != Some(start))
        {
            return Err(Error::Invalid("snapshot generation or parent position"));
        }
        if self.generation > MAX_GENERATIONS || self.map_count > MAX_CHUNKS as u64 {
            return Err(Error::Limit("snapshot generation or map count"));
        }
        let map_len = self.map_count * 8;
        if self.metadata_len < 4 {
            return Err(Error::Invalid("snapshot metadata length"));
        }
        if self.metadata_len > MAX_FRAME_INDEX_BYTES.saturating_sub(map_len) {
            return Err(Error::Limit("snapshot frame index bytes"));
        }
        let add = |base: u64, length: u64| {
            base.checked_add(length)
                .filter(|end| *end <= MAX_ARCHIVE)
                .ok_or(Error::Limit("snapshot archive bytes"))
        };
        let data_start = add(start, FRAME_RECORD_LEN as u64)?;
        let metadata_start = add(data_start, self.data_len)?;
        let map_start = add(metadata_start, self.metadata_len)?;
        let directory_start = add(map_start, map_len)?;
        let footer_start = add(directory_start, FRAME_RECORD_LEN as u64)?;
        let end = add(footer_start, FRAME_RECORD_LEN as u64)?;
        Ok(FrameLayout {
            start,
            data_start,
            metadata_start,
            map_start,
            directory_start,
            footer_start,
            end,
        })
    }
}

/// The encoded DATA length belongs to each generation's virtual 0.1
/// projection. Its chunks are still contiguous from the 0.1 header onward.
pub fn parse_virtual_metadata(bytes: &[u8], digest: &[u8; 32]) -> Result<Metadata> {
    if bytes.len() as u64 > MAX_FRAME_INDEX_BYTES {
        return Err(Error::Limit("snapshot metadata bytes"));
    }
    if blake3::hash(bytes).as_bytes() != digest {
        return Err(Error::Invalid("snapshot metadata digest"));
    }
    manifest::decode_metadata(bytes, HEADER_LEN as u64, None, 64 << 20, false)
}

/// A clean sequential write can stop in the next header. Compare all known
/// fields which are physically present. Size fields can be incomplete.
pub fn partial_frame_header_matches(
    bytes: &[u8],
    generation: u64,
    parent_footer_offset: u64,
    parent_footer_digest: [u8; 32],
) -> bool {
    let expected = FrameHeader {
        generation,
        parent_footer_offset,
        data_len: 0,
        metadata_len: 0,
        map_count: 0,
        parent_footer_digest,
    }
    .encode();
    if bytes.len() >= FRAME_RECORD_LEN {
        return false;
    }
    let prefix = &bytes[..bytes.len().min(FRAME_FIELDS_LEN)];
    if !prefix
        .iter()
        .enumerate()
        .all(|(i, b)| (24..48).contains(&i) || *b == expected[i])
    {
        return false;
    }
    bytes.get(FRAME_FIELDS_LEN..).is_none_or(|checksum| {
        let digest = blake3::hash(&bytes[..FRAME_FIELDS_LEN]);
        digest.as_bytes().starts_with(checksum)
    })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FrameDirectory {
    pub metadata_digest: [u8; 32],
    pub map_digest: [u8; 32],
}

impl FrameDirectory {
    pub fn encode(&self, layout: &FrameLayout) -> Record {
        let mut bytes = [0; FRAME_RECORD_LEN];
        bytes[..8].copy_from_slice(DIRECTORY_TAG);
        bytes[8..40].copy_from_slice(&self.metadata_digest);
        bytes[40..72].copy_from_slice(&self.map_digest);
        put_word(&mut bytes, 72, layout.data_start);
        put_word(&mut bytes, 80, layout.metadata_start);
        put_word(&mut bytes, 88, layout.map_start);
        bytes
    }

    pub fn parse(bytes: &Record, layout: &FrameLayout) -> Result<Self> {
        let directory = Self {
            metadata_digest: field(bytes, 8),
            map_digest: field(bytes, 40),
        };
        if bytes != &directory.encode(layout) {
            return Err(Error::Invalid("snapshot directory magic or positions"));
        }
        Ok(directory)
    }
}

pub fn encode_commit_footer(
    header: &Record,
    directory: &Record,
    layout: &FrameLayout,
    generation: u64,
) -> Record {
    let mut bytes = [0; FRAME_RECORD_LEN];
    bytes[..8].copy_from_slice(COMMIT_TAG);
    put_word(&mut bytes, 8, layout.start);
    put_word(&mut bytes, 16, layout.directory_start);
    put_word(&mut bytes, 24, layout.end);
    put_word(&mut bytes, 32, generation);
    let mut digest = blake3::Hasher::new();
    digest.update(header);
    digest.update(directory);
    bytes[40..72].copy_from_slice(digest.finalize().as_bytes());
    bytes
}

pub fn parse_commit_footer(
    footer: &Record,
    header: &Record,
    directory: &Record,
    layout: &FrameLayout,
    generation: u64,
) -> Result<()> {
    if footer != &encode_commit_footer(header, directory, layout, generation) {
        return Err(Error::Invalid("snapshot commit footer"));
    }
    Ok(())
}

/// Recognize a conflicting end record without making it a candidate commit.
pub fn looks_like_commit_at_end(footer: &Record, start: u64, end: u64, generation: u64) -> bool {
    footer.starts_with(COMMIT_TAG)
        && word(footer, 8) == start
        && word(footer, 16).checked_add(2 * FRAME_RECORD_LEN as u64) == Some(end)
        && word(footer, 24) == end
        && word(footer, 32) == generation
        && footer[72..] == [0; 24]
}
