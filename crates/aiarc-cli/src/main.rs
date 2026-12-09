use aiarc_core::snapshot::SnapshotArchive;
use aiarc_core::{
    ArchiveReader, Error, LocalFile, MAX_ZSTD_DICTIONARY, PackOptions, ReadAt, Result,
    pack_directory, pack_directory_with_dictionary,
};
use clap::{Parser, Subcommand, ValueEnum};
use serde::Serialize;
use serde_json::json;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
#[cfg(feature = "intelligence")]
mod intelligence;
#[cfg(feature = "protection")]
mod protection;
#[cfg(feature = "remote")]
mod remote;
mod snapshot;
mod sync;

#[derive(Parser)]
#[command(
    name = "aiarc",
    version,
    about = "Create and read Intelligent Archives"
)]
struct Args {
    #[command(subcommand)]
    command: Command,
}

#[derive(Clone, Copy, ValueEnum)]
enum Compression {
    Fast,
    Balanced,
    High,
}
impl Compression {
    fn level(self) -> i32 {
        match self {
            Self::Fast => 1,
            Self::Balanced => 3,
            Self::High => 15,
        }
    }
}

#[derive(Subcommand)]
enum Command {
    /// Write an opt-in index to a new archive or a private local sidecar.
    #[cfg(feature = "intelligence")]
    Index(intelligence::Index),
    /// Discover direct access capabilities without reading original DATA.
    #[cfg(feature = "intelligence")]
    Context {
        #[command(subcommand)]
        command: intelligence::Context,
    },
    /// Show the availability and revision of local embedding models.
    #[cfg(feature = "intelligence")]
    Models {
        #[arg(long)]
        json: bool,
    },
    /// Serve allowlisted local archives to an MCP client.
    #[cfg(feature = "mcp")]
    Mcp {
        #[command(subcommand)]
        command: McpCommand,
    },
    /// Pack the contents of one directory into a new archive.
    Pack {
        input: PathBuf,
        #[arg(long)]
        output: PathBuf,
        #[arg(long, value_enum, default_value = "balanced")]
        compression: Compression,
        /// Use a trained Zstd dictionary of up to 4096 bytes for small chunks.
        #[arg(long)]
        dictionary: Option<PathBuf>,
        #[arg(long)]
        json: bool,
    },
    /// Restore selected entries (default all) into a new directory.
    Extract {
        archive: PathBuf,
        #[arg(long)]
        output: PathBuf,
        #[arg(long = "path")]
        paths: Vec<String>,
        #[arg(long)]
        json: bool,
    },
    #[command(flatten)]
    Query(QueryCommand),
    /// Create, update, recover or export local snapshot archives.
    Snapshot {
        #[command(subcommand)]
        command: snapshot::Command,
    },
    /// Transfer missing archive objects through a local sync store.
    Sync {
        #[command(subcommand)]
        command: sync::Command,
        #[arg(long, global = true)]
        json: bool,
    },
    /// Encrypt or access an encrypted local archive.
    #[cfg(feature = "protection")]
    Protect {
        #[command(subcommand)]
        command: protection::ProtectCommand,
    },
    /// Manage signing keys and detached Ed25519 signatures.
    #[cfg(feature = "protection")]
    Signature {
        #[command(subcommand)]
        command: protection::SignatureCommand,
    },
    /// Read a pinned object using bounded HTTP Range requests.
    #[cfg(feature = "remote")]
    Remote(remote::Remote),
}

#[derive(Subcommand)]
enum QueryCommand {
    /// Report container sizes, codecs and optional sections.
    Inspect {
        archive: PathBuf,
        #[arg(long)]
        json: bool,
    },
    /// List a page in UTF-8 byte order. Resume with --after.
    List {
        archive: PathBuf,
        #[arg(long)]
        prefix: Option<String>,
        #[arg(long)]
        after: Option<String>,
        #[arg(long, default_value_t = 100, value_parser = clap::value_parser!(u32).range(1..=1000))]
        limit: u32,
        #[arg(long)]
        json: bool,
    },
    /// Stream one file or an exact byte range to stdout.
    Read {
        archive: PathBuf,
        #[arg(long)]
        path: String,
        #[arg(long, requires = "length")]
        offset: Option<u64>,
        #[arg(long, requires = "offset")]
        length: Option<u64>,
    },
    /// Check structure (default) or every file, chunk and stored section.
    Verify {
        archive: PathBuf,
        #[arg(long, conflicts_with = "full")]
        structure: bool,
        #[arg(long)]
        full: bool,
        #[arg(long)]
        json: bool,
    },
    /// Search archive metadata or derived context and report evidence.
    #[cfg(feature = "intelligence")]
    Search(intelligence::Search),
}

#[cfg(feature = "mcp")]
#[derive(Subcommand)]
enum McpCommand {
    /// Serve read-only tools over stdin/stdout until the client disconnects.
    Serve {
        #[arg(long = "allow-archive", required = true)]
        archives: Vec<PathBuf>,
        /// Optional operator-selected local model ID.
        #[arg(long)]
        model: Option<String>,
        /// Private local search index for exactly one allowed archive.
        #[arg(long)]
        index_path: Option<PathBuf>,
    },
}

#[cfg(feature = "intelligence")]
fn open(path: &Path) -> Result<ArchiveReader<LocalFile>> {
    ArchiveReader::open(LocalFile::open(path)?)
}
fn write_json(out: &mut impl Write, value: &impl Serialize, pretty: bool) -> Result<()> {
    let result = if pretty {
        serde_json::to_writer_pretty(&mut *out, value)
    } else {
        serde_json::to_writer(&mut *out, value)
    };
    result.map_err(io::Error::other)?;
    writeln!(out)?;
    Ok(())
}

fn report_verification(out: &mut impl Write, full: bool, json: bool) -> Result<()> {
    let mode = if full { "full" } else { "structure" };
    if json {
        write_json(out, &json!({"schema_version": 1, "verified": mode}), false)
    } else {
        writeln!(out, "verified: {mode}")?;
        Ok(())
    }
}

fn check_snapshot_tail<R: ReadAt>(archive: &SnapshotArchive<R>, allow_tail: bool) -> Result<()> {
    if !allow_tail && archive.recovery_bytes() != 0 {
        return Err(Error::Invalid(
            "protected snapshot contains an incomplete append",
        ));
    }
    snapshot::warn_recovery(archive)
}

fn extract_from_source<R: ReadAt>(
    source: R,
    paths: &[String],
    output: &Path,
    allow_tail: bool,
) -> Result<Vec<String>> {
    if snapshot::is_snapshot(&source)? {
        let archive = SnapshotArchive::open(source)?;
        check_snapshot_tail(&archive, allow_tail)?;
        archive.view(None)?.extract(paths, output)
    } else {
        ArchiveReader::open(source)?.extract(paths, output)
    }
}

fn report_extraction(out: &mut impl Write, warnings: Vec<String>, json: bool) -> Result<()> {
    if json {
        write_json(
            out,
            &serde_json::json!({"schema_version": 1, "extracted": true, "warnings": warnings}),
            false,
        )?;
    } else {
        for warning in warnings {
            writeln!(io::stderr().lock(), "warning: {warning}")?;
        }
    }
    Ok(())
}

impl QueryCommand {
    fn archive(&self) -> &Path {
        match self {
            Self::Inspect { archive, .. }
            | Self::List { archive, .. }
            | Self::Read { archive, .. }
            | Self::Verify { archive, .. } => archive,
            #[cfg(feature = "intelligence")]
            Self::Search(args) => &args.archive,
        }
    }

    fn execute_local(self, stdout: &mut impl Write) -> Result<()> {
        let source = LocalFile::open(self.archive())?;
        self.execute_source(source, true, stdout)
    }

    fn execute_source<R: ReadAt>(
        self,
        source: R,
        allow_tail: bool,
        stdout: &mut impl Write,
    ) -> Result<()> {
        if !snapshot::is_snapshot(&source)? {
            return self.execute(&ArchiveReader::open(source)?, stdout);
        }
        let archive = SnapshotArchive::open(source)?;
        check_snapshot_tail(&archive, allow_tail)?;
        match self {
            Self::Inspect { json, .. } => {
                let generation = archive
                    .history()
                    .last()
                    .ok_or(Error::Invalid("missing snapshot generation"))?;
                write_json(
                    stdout,
                    &json!({
                        "schema_version": 1,
                        "format_version": "0.2",
                        "archive_size": generation.committed_end + archive.recovery_bytes(),
                        "generation": generation.generation,
                        "committed_end": generation.committed_end,
                        "recovery_bytes": archive.recovery_bytes(),
                        "projected_basic": archive.view(None)?.inspect()?,
                    }),
                    !json,
                )
            }
            Self::Verify { full, json, .. } => {
                if full {
                    archive.verify_full()?;
                } else {
                    archive.check_identity()?;
                }
                report_verification(stdout, full, json)
            }
            other => other.execute(&archive.view(None)?, stdout),
        }
    }

    fn execute<R: ReadAt>(self, reader: &ArchiveReader<R>, stdout: &mut impl Write) -> Result<()> {
        match self {
            #[cfg(feature = "intelligence")]
            Self::Search(args) => intelligence::search(reader, args, stdout)?,
            Self::Inspect { json, .. } => {
                write_json(stdout, &reader.inspect()?, !json)?;
            }
            Self::List {
                archive: _,
                prefix,
                after,
                limit,
                json,
            } => {
                let page = reader.list(prefix.as_deref(), after.as_deref(), limit as usize)?;
                if json {
                    write_json(stdout, &page, false)?;
                } else {
                    for f in page.entries {
                        writeln!(
                            stdout,
                            "{}\t{}\t{}",
                            if f.kind == 0 { "file" } else { "dir" },
                            f.size,
                            f.path.escape_debug()
                        )?;
                    }
                    if let Some(cursor) = page.next_cursor {
                        writeln!(
                            io::stderr().lock(),
                            "next cursor: {}",
                            cursor.escape_debug()
                        )?;
                    }
                }
            }
            Self::Read {
                archive: _,
                path,
                offset,
                length,
            } => {
                if let (Some(start), Some(n)) = (offset, length) {
                    stdout.write_all(&reader.read_range(&path, start, n)?)?;
                } else {
                    reader.copy_file_to(&path, stdout)?;
                }
            }
            Self::Verify {
                archive: _,
                full,
                json,
                ..
            } => {
                if full {
                    reader.verify_full()?;
                }
                report_verification(stdout, full, json)?;
            }
        }
        Ok(())
    }
}

fn run(command: Command) -> Result<()> {
    let mut stdout = io::stdout().lock();
    match command {
        #[cfg(feature = "intelligence")]
        Command::Index(args) => intelligence::index(args, &mut stdout)?,
        #[cfg(feature = "intelligence")]
        Command::Context { command } => intelligence::context(command, &mut stdout)?,
        #[cfg(feature = "intelligence")]
        Command::Models { json } => intelligence::models(json, &mut stdout)?,
        #[cfg(feature = "mcp")]
        Command::Mcp {
            command:
                McpCommand::Serve {
                    archives,
                    model,
                    index_path,
                },
        } => {
            drop(stdout);
            return aiarc_mcp::serve_with_index(&archives, model.as_deref(), index_path.as_deref())
                .map_err(|e| Error::Io(io::Error::other(e)));
        }
        Command::Pack {
            input,
            output,
            compression,
            dictionary,
            json,
        } => {
            let options = PackOptions {
                compression_level: compression.level(),
            };
            if let Some(path) = dictionary {
                let source = LocalFile::open(&path)?;
                let size = source.len()?;
                if !(8..=MAX_ZSTD_DICTIONARY as u64).contains(&size) {
                    return Err(Error::Policy("Zstd dictionary must be 8 to 4096 bytes"));
                }
                let mut bytes = vec![0; size as usize];
                source.read_exact_at(0, &mut bytes)?;
                pack_directory_with_dictionary(&input, &output, &options, &bytes)?;
            } else {
                pack_directory(&input, &output, &options)?;
            }
            if json {
                write_json(
                    &mut stdout,
                    &json!({"schema_version":1,"packed":true}),
                    false,
                )?;
            }
        }
        Command::Extract {
            archive,
            output,
            paths,
            json,
        } => {
            let source = LocalFile::open(&archive)?;
            let warnings = extract_from_source(source, &paths, &output, true)?;
            report_extraction(&mut stdout, warnings, json)?;
        }
        Command::Query(query) => query.execute_local(&mut stdout)?,
        Command::Snapshot { command } => snapshot::run(command, &mut stdout)?,
        Command::Sync { command, json } => sync::run(command, &mut stdout, json)?,
        #[cfg(feature = "protection")]
        Command::Protect { command } => protection::run(command, &mut stdout)?,
        #[cfg(feature = "protection")]
        Command::Signature { command } => protection::run_signature(command, &mut stdout)?,
        #[cfg(feature = "remote")]
        Command::Remote(args) => remote::run(args, &mut stdout)?,
    }
    stdout.flush()?;
    Ok(())
}

fn diagnostic(json: bool, code: u8, message: &str) {
    let mut err = io::stderr().lock();
    if json {
        let _ = write_json(
            &mut err,
            &json!({"schema_version":1, "error":{"code":code, "message":message}}),
            false,
        );
    } else {
        let _ = writeln!(err, "{message}");
    }
}

fn main() -> ExitCode {
    let json = std::env::args_os().any(|a| a == "--json");
    let args = match Args::try_parse() {
        Ok(args) => args,
        Err(e) if e.use_stderr() => {
            // clap may quote the offending argument, including a signed URL.
            if std::env::args_os().nth(1).is_some_and(|a| a == "remote") {
                diagnostic(json, 2, &format!("{}; see 'aiarc remote --help'", e.kind()));
            } else {
                diagnostic(json, 2, &e.to_string());
            }
            return ExitCode::from(2);
        }
        Err(e) => {
            let _ = e.print();
            return ExitCode::SUCCESS;
        }
    };
    match run(args.command) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            let code = Error::exit_code(&e) as u8;
            diagnostic(json, code, &e.to_string());
            ExitCode::from(code)
        }
    }
}
