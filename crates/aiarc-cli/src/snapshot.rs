use super::write_json;
use aiarc_core::snapshot::{GenerationInfo, SnapshotArchive, is_snapshot_header};
use aiarc_core::{LocalFile, ReadAt, Result, snapshot_write};
use clap::Subcommand;
use serde::Serialize;
use serde_json::json;
use std::io::{self, Write};
use std::path::PathBuf;

#[derive(Subcommand)]
pub(super) enum Command {
    /// Create generation 1 from a verified Basic 0.1 archive.
    Create {
        source: PathBuf,
        #[arg(long)]
        output: PathBuf,
        #[arg(long)]
        json: bool,
    },
    /// Append a generation from a complete Basic 0.1 archive; removed files remain in older generations.
    Update {
        archive: PathBuf,
        source: PathBuf,
        #[arg(long)]
        json: bool,
    },
    /// List retained generations and any incomplete append.
    #[command(
        long_about = "List generations and any incomplete append. Removed files remain in earlier generations. Use snapshot compact to retain fewer generations in a new Snapshot 0.2 archive."
    )]
    List {
        archive: PathBuf,
        #[arg(long)]
        json: bool,
    },
    /// Export one generation as a compact Basic 0.1 archive; the source history retains all generations.
    Export {
        archive: PathBuf,
        #[arg(long)]
        generation: Option<u64>,
        #[arg(long)]
        output: PathBuf,
    },
    /// Retain the latest generations in a new Snapshot 0.2 archive, numbered from 1.
    Compact {
        archive: PathBuf,
        #[arg(long)]
        keep_last: u64,
        #[arg(long)]
        output: PathBuf,
        #[arg(long)]
        json: bool,
    },
    /// Discard a recognized incomplete append, preserving committed generations.
    Recover {
        archive: PathBuf,
        #[arg(long)]
        json: bool,
    },
}

#[derive(Serialize)]
struct CommitReport {
    schema_version: u8,
    #[serde(flatten)]
    commit: GenerationInfo,
}

fn report_commit(stdout: &mut impl Write, commit: GenerationInfo, json: bool) -> Result<()> {
    write_json(
        stdout,
        &CommitReport {
            schema_version: 1,
            commit,
        },
        !json,
    )
}

pub(super) fn is_snapshot(source: &impl ReadAt) -> Result<bool> {
    let mut header = [0; 64];
    if source.len()? < header.len() as u64 {
        return Ok(false);
    }
    source.read_exact_at(0, &mut header)?;
    Ok(is_snapshot_header(&header))
}

pub(super) fn warn_recovery(archive: &SnapshotArchive<impl ReadAt>) -> Result<()> {
    let incomplete = archive.recovery_bytes();
    if incomplete != 0 {
        writeln!(
            io::stderr().lock(),
            "warning: {incomplete} bytes of an incomplete append ignored; see 'aiarc snapshot recover --help'"
        )?;
    }
    Ok(())
}

pub(super) fn run(command: Command, stdout: &mut impl Write) -> Result<()> {
    match command {
        Command::Create {
            source,
            output,
            json,
        } => report_commit(stdout, snapshot_write::create(&source, &output)?, json),
        Command::Update {
            archive,
            source,
            json,
        } => report_commit(stdout, snapshot_write::append(&archive, &source)?, json),
        Command::List { archive, json } => {
            let snapshot = SnapshotArchive::open(LocalFile::open(&archive)?)?;
            let generations: Vec<_> = snapshot.history().collect();
            snapshot.check_identity()?;
            write_json(
                stdout,
                &json!({
                    "schema_version": 1,
                    "format_version": "0.2",
                    "generations": generations,
                    "recovery_bytes": snapshot.recovery_bytes(),
                }),
                !json,
            )
        }
        Command::Export {
            archive,
            generation,
            output,
        } => snapshot_write::export(&archive, generation, &output),
        Command::Compact {
            archive,
            keep_last,
            output,
            json,
        } => {
            #[derive(Serialize)]
            struct Report {
                schema_version: u8,
                #[serde(flatten)]
                compaction: snapshot_write::CompactionInfo,
            }
            write_json(
                stdout,
                &Report {
                    schema_version: 1,
                    compaction: snapshot_write::compact(&archive, keep_last, &output)?,
                },
                !json,
            )
        }
        Command::Recover { archive, json } => write_json(
            stdout,
            &json!({"schema_version": 1, "removed_bytes": snapshot_write::recover(&archive)?}),
            !json,
        ),
    }
}
