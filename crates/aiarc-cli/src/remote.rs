use super::{QueryCommand, write_json};
use aiarc_core::{ArchiveReader, Error, ReadLimits, Result};
use aiarc_http::{HttpOptions, HttpSource};
use clap::Args;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use tempfile::NamedTempFile;

#[derive(Args)]
pub struct Remote {
    /// Restrict requests to this exact host (repeatable).
    #[arg(long = "allow-host")]
    hosts: Vec<String>,
    /// Permit a literal loopback address for a local test origin.
    #[arg(long)]
    allow_loopback: bool,
    /// Maximum cumulative response body bytes, including retries.
    #[arg(long)]
    max_transfer_bytes: Option<u64>,
    /// Maximum number of HTTP attempts, including identity checks.
    #[arg(long)]
    max_requests: Option<u64>,
    /// Write counters to a new local JSON file after the source opens.
    #[arg(long)]
    stats: Option<PathBuf>,
    #[command(subcommand)]
    query: QueryCommand,
}

pub fn run(args: Remote, stdout: &mut impl Write) -> Result<()> {
    #[cfg(feature = "intelligence")]
    if let QueryCommand::Search(search) = &args.query {
        search.validate_embedded_only()?;
    }
    let stats_file = args.stats.as_deref().map(prepare_stats).transpose()?;
    let defaults = HttpOptions::default();
    let options = HttpOptions {
        allow_loopback: args.allow_loopback,
        allowed_hosts: args.hosts,
        max_transfer_bytes: args
            .max_transfer_bytes
            .unwrap_or(defaults.max_transfer_bytes),
        max_requests: args.max_requests.unwrap_or(defaults.max_requests),
        ..defaults
    };
    let limits = ReadLimits {
        metadata_bytes: options.max_transfer_bytes.min(16 << 20),
        ..ReadLimits::default()
    };
    let url = args
        .query
        .archive()
        .to_str()
        .ok_or(Error::Policy("URL must be UTF-8"))?;
    let source = HttpSource::open(url, options)?;
    let result = ArchiveReader::open_with_memory_limit(source.clone(), limits, 96 << 20).and_then(
        |reader| {
            // File streaming may exceed memory. Other replies fit the Core's range,
            // listing and search limits; validate the snapshot before delivering them.
            if matches!(args.query, QueryCommand::Read { offset: None, .. }) {
                return args.query.execute(&reader, stdout);
            }
            let mut output = Vec::new();
            args.query.execute(&reader, &mut output)?;
            reader.check_identity()?;
            stdout.write_all(&output)?;
            Ok(())
        },
    );
    if let Some((mut stats, path)) = stats_file {
        write_json(&mut stats, &source.metrics(), true)?;
        stats.persist_noclobber(path).map_err(|e| e.error)?;
    }
    result
}

fn prepare_stats(path: &Path) -> Result<(NamedTempFile, &Path)> {
    match path.symlink_metadata() {
        Ok(_) => return Err(Error::Policy("stats output already exists")),
        Err(e) if e.kind() == io::ErrorKind::NotFound => (),
        Err(e) => return Err(e.into()),
    }
    let directory = path.parent().unwrap_or(Path::new("."));
    Ok((NamedTempFile::new_in(directory)?, path))
}
