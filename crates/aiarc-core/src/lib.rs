//! Local, lossless access to experimental AIARC 0.1 Basic archives.
pub mod codec;
#[cfg(any(unix, windows))]
mod extract;
#[cfg(any(unix, windows))]
mod fsutil;
#[cfg(any(unix, windows))]
mod local_file;
#[cfg(all(
    any(feature = "protection", feature = "private-output"),
    any(unix, windows)
))]
mod plaintext_stage;
#[cfg(all(feature = "private-output", any(unix, windows)))]
mod private_output;
#[cfg(all(feature = "private-output", any(unix, windows)))]
pub use private_output::publish_private_sidecar;
mod preview;
#[cfg(all(feature = "protection", any(unix, windows)))]
pub mod protection;
mod read_at;
mod reader;
#[cfg(all(feature = "protection", any(unix, windows)))]
pub mod signatures;
pub mod snapshot;
#[cfg(any(unix, windows))]
pub mod snapshot_write;
#[cfg(any(unix, windows))]
pub mod sync;
#[cfg(any(unix, windows))]
mod sync_store;
#[cfg(any(unix, windows))]
mod writer;

pub use aiarc_format::{
    ChunkRecord, Error, FileRecord, INTELLIGENCE_INDEX, MAX_INTELLIGENCE_INDEX,
    MAX_ZSTD_DICTIONARY, Result,
};
#[cfg(any(unix, windows))]
pub use extract::ExtractPolicy;
#[cfg(any(unix, windows))]
pub use local_file::LocalFile;
pub use preview::Preview;
pub use read_at::{MemorySource, ReadAt};
pub use reader::{ArchiveReader, Inspection, Page, ReadLimits};
#[cfg(any(unix, windows))]
pub use writer::{
    MAX_PACK_SELECTION, PackOptions, pack_directory, pack_directory_with_dictionary,
    pack_selection_with_progress, pack_with_progress,
};

#[cfg(all(feature = "protection", any(unix, windows)))]
fn validate_complete_archive(source: &impl ReadAt, full: bool) -> Result<()> {
    let mut header = [0; aiarc_format::HEADER_LEN];
    source.read_exact_at(0, &mut header)?;
    if snapshot::is_snapshot_header(&header) {
        let snapshot = snapshot::SnapshotArchive::open(source)?;
        if snapshot.recovery_bytes() != 0 {
            return Err(Error::Policy("recover the snapshot before protecting it"));
        }
        if full {
            snapshot.verify_full()?;
        }
    } else {
        let reader = ArchiveReader::open(source)?;
        if full {
            reader.verify_full()?;
        }
    }
    source.check_identity()
}
