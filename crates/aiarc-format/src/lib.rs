//! Wire structures and bounded validation for Intelligent Archive Basic 0.1.
#![forbid(unsafe_code)]

mod envelope;
mod manifest;
mod path;
mod preview;
pub mod snapshot;

pub use envelope::*;
pub use manifest::{
    encode_metadata, parse_metadata, parse_metadata_with_budget, parse_metadata_with_dictionary,
};
pub use path::{collision_key, validate_path};
pub use preview::*;
use serde::Serialize;

pub const MAX_ARCHIVE: u64 = 1 << 40;
pub const MAX_LOGICAL: u64 = 1 << 40;
pub const MAX_METADATA: u64 = 256 << 20;
pub const MAX_FILES: usize = 1_000_000;
pub const MAX_CHUNKS: usize = 2_000_000;
pub const MAX_REFS: usize = 4_000_000;
pub const MAX_CHUNK: u32 = 1 << 20;
/// Optional Intelligence 1 SQLite image. Its contents are interpreted outside the Basic reader.
pub const INTELLIGENCE_INDEX: u32 = 0x300;
pub const MAX_INTELLIGENCE_INDEX: usize = 64 << 20;

/// Required header bit and section for the 0.1 trained Zstandard dictionary extension.
pub const REQUIRED_ZSTD_DICTIONARY: u64 = 1;
pub const ZSTD_DICTIONARY: u32 = 0x400;
pub const CODEC_ZSTD_DICTIONARY: u8 = 2;
pub const MAX_ZSTD_DICTIONARY: usize = 4096;
pub const MAX_DICTIONARY_CHUNK: u32 = 4096;

#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("invalid archive: {0}")]
    Invalid(&'static str),
    #[error("invalid archive: encrypted block authentication failed")]
    Authentication,
    #[error("unsupported feature: {0}")]
    Unsupported(&'static str),
    #[error("resource limit: {0}")]
    Limit(&'static str),
    #[error("safety policy: {0}")]
    Policy(&'static str),
    #[error("I/O: {0}")]
    Io(#[from] std::io::Error),
}
impl Error {
    pub fn exit_code(&self) -> i32 {
        match self {
            Self::Invalid(_) | Self::Authentication => 3,
            Self::Unsupported(_) => 4,
            Self::Io(_) => 5,
            Self::Limit(_) => 6,
            Self::Policy(_) => 7,
        }
    }
}
pub type Result<T> = std::result::Result<T, Error>;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct FileRecord {
    pub id: u64,
    pub path: String,
    pub kind: u8,
    pub size: u64,
    pub mode: Option<u16>,
    pub mtime_sec: Option<i64>,
    pub mtime_nsec: Option<u32>,
    pub content_digest: Option<[u8; 32]>,
    pub chunk_ids: Vec<u64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ChunkRecord {
    pub id: u64,
    pub digest: [u8; 32],
    pub raw_len: u32,
    pub stored_offset: u64,
    pub stored_len: u32,
    pub codec_id: u8,
}

#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct Metadata {
    pub files: Vec<FileRecord>,
    pub chunks: Vec<ChunkRecord>,
}
