//! Native archive context adapter for the local Lance feasibility tool.
use aiarc_core::{ArchiveReader, LocalFile};
use aiarc_intelligence::exchange;
use std::error::Error;
use std::io::{self, Read, Write};
use std::path::Path;

const MAX_JSON_BYTES: usize = 64 << 20;

fn run() -> Result<(), Box<dyn Error>> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    match args.as_slice() {
        [command, input] if command == "export" => {
            let reader = ArchiveReader::open(LocalFile::open(Path::new(input))?)?;
            let mut output = io::BufWriter::new(io::stdout().lock());
            serde_json::to_writer(&mut output, &exchange::export(&reader)?)?;
            writeln!(output)?;
            Ok(())
        }
        [command, input, output] if command == "import" => {
            let mut json = Vec::new();
            io::stdin()
                .lock()
                .take(MAX_JSON_BYTES as u64 + 1)
                .read_to_end(&mut json)?;
            if json.len() > MAX_JSON_BYTES {
                return Err("context JSON exceeds 64 MiB".into());
            }
            let context = serde_json::from_slice(&json)?;
            let reader = ArchiveReader::open(LocalFile::open(Path::new(input))?)?;
            let index = exchange::import(&reader, context)?;
            reader.write_intelligence_archive(Path::new(output), &index)?;
            Ok(())
        }
        _ => Err(
            "usage: aiarc_lance_context export ARCHIVE | import BASIC_ARCHIVE OUTPUT_ARCHIVE"
                .into(),
        ),
    }
}

fn main() {
    if let Err(error) = run() {
        eprintln!("aiarc_lance_context: {error}");
        std::process::exit(1);
    }
}
