use aiarc_core::{Result, sync};
use clap::Subcommand;
use serde_json::json;
use std::io::Write;
use std::path::PathBuf;

#[derive(Subcommand)]
pub(super) enum Command {
    /// Initialize an empty store at a new directory path.
    Init { store: PathBuf },
    /// Report the current committed manifest, or null for an empty store.
    Head { store: PathBuf },
    /// Reuse immutable objects and commit only against the explicitly expected HEAD.
    Push {
        store: PathBuf,
        source: PathBuf,
        /// Current manifest digest, or 'none' for an empty store.
        #[arg(long)]
        expect: String,
        /// Snapshot generation to export. By default, export its latest generation.
        #[arg(long)]
        generation: Option<u64>,
    },
    /// Restore the current or an older committed archive to a new file.
    Pull {
        store: PathBuf,
        #[arg(long)]
        output: PathBuf,
        /// Older committed manifest digest, taken from a prior push receipt.
        #[arg(long)]
        manifest: Option<String>,
    },
    /// Copy the entire committed history into a new store without unreferenced objects.
    Compact {
        store: PathBuf,
        #[arg(long)]
        output: PathBuf,
    },
}

pub(super) fn run(command: Command, stdout: &mut impl Write, compact: bool) -> Result<()> {
    let pretty = !compact;
    match command {
        Command::Init { store } => {
            sync::init(&store)?;
            crate::write_json(
                stdout,
                &json!({"schema_version": 1, "initialized": true}),
                pretty,
            )
        }
        Command::Head { store } => crate::write_json(
            stdout,
            &json!({"schema_version": 1, "manifest": sync::head(&store)?}),
            pretty,
        ),
        Command::Push {
            store,
            source,
            expect,
            generation,
        } => {
            let expected = (expect != "none").then_some(expect.as_str());
            crate::write_json(
                stdout,
                &sync::push(&store, &source, expected, generation)?,
                pretty,
            )
        }
        Command::Pull {
            store,
            output,
            manifest,
        } => crate::write_json(
            stdout,
            &sync::pull(&store, &output, manifest.as_deref())?,
            pretty,
        ),
        Command::Compact { store, output } => {
            crate::write_json(stdout, &sync::compact(&store, &output)?, pretty)
        }
    }
}
