#[cfg(feature = "intelligence")]
use super::intelligence;
use super::{QueryCommand, extract_from_source, report_extraction, write_json};
use aiarc_core::protection::{EncryptedSource, decrypt_archive, encrypt_archive};
use aiarc_core::{Error, LocalFile, Result, signatures};
use clap::{Args, Subcommand};
use serde_json::json;
use std::io::{self, IsTerminal, Read, Write};
use std::path::{Path, PathBuf};
use zeroize::Zeroizing;

const MAX_SECRET_BYTES: usize = 4096;

#[derive(Args)]
pub(super) struct Credentials {
    /// Read one UTF-8 passphrase from piped stdin instead of the hidden terminal prompt.
    #[arg(long)]
    passphrase_stdin: bool,
}

impl Credentials {
    fn read(self, confirm: bool) -> Result<Zeroizing<Vec<u8>>> {
        let passphrase = if self.passphrase_stdin {
            let stdin = io::stdin();
            if stdin.is_terminal() {
                return Err(Error::Policy("passphrase stdin requires redirected input"));
            }
            let mut bytes = Zeroizing::new(Vec::with_capacity(MAX_SECRET_BYTES + 3));
            stdin
                .lock()
                .take((MAX_SECRET_BYTES + 3) as u64)
                .read_to_end(&mut bytes)?;
            if bytes.ends_with(b"\r\n") {
                let length = bytes.len();
                bytes.truncate(length - 2);
            } else if bytes.last() == Some(&b'\n') {
                bytes.pop();
            }
            bytes
        } else {
            let first = Zeroizing::new(rpassword::prompt_password("Passphrase: ")?.into_bytes());
            if confirm {
                let second =
                    Zeroizing::new(rpassword::prompt_password("Repeat passphrase: ")?.into_bytes());
                if *first != *second {
                    return Err(Error::Policy("passphrase confirmation differs"));
                }
            }
            first
        };
        if passphrase.is_empty() || passphrase.len() > MAX_SECRET_BYTES {
            return Err(Error::Policy("passphrase must contain 1–4096 bytes"));
        }
        if std::str::from_utf8(&passphrase).is_err()
            || passphrase.iter().any(|&b| matches!(b, 0 | b'\r' | b'\n'))
        {
            return Err(Error::Policy("passphrase must be one UTF-8 line"));
        }
        Ok(passphrase)
    }

    fn unlock(self, archive: &Path) -> Result<EncryptedSource<LocalFile>> {
        EncryptedSource::open(LocalFile::open_stable(archive)?, &self.read(false)?)
    }
}

#[derive(Subcommand)]
pub(super) enum ProtectCommand {
    /// Encrypt an entire complete 0.1 or 0.2 archive into a new 0.3 file.
    Encrypt {
        archive: PathBuf,
        #[arg(long)]
        output: PathBuf,
        #[command(flatten)]
        credentials: Credentials,
    },
    /// Write an authenticated plaintext archive to a new file.
    Decrypt {
        archive: PathBuf,
        #[arg(long)]
        output: PathBuf,
        #[command(flatten)]
        credentials: Credentials,
    },
    /// List the newest generation without creating a plaintext archive.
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
        #[command(flatten)]
        credentials: Credentials,
    },
    /// Read a file or range from the newest generation.
    Read {
        archive: PathBuf,
        #[arg(long)]
        path: String,
        #[arg(long, requires = "length")]
        offset: Option<u64>,
        #[arg(long, requires = "offset")]
        length: Option<u64>,
        #[command(flatten)]
        credentials: Credentials,
    },
    /// Search the newest generation without creating a plaintext archive.
    #[cfg(feature = "intelligence")]
    Search {
        #[command(flatten)]
        args: intelligence::Search,
        #[command(flatten)]
        credentials: Credentials,
    },
    /// Extract selected files to a new directory.
    Extract {
        archive: PathBuf,
        #[arg(long)]
        output: PathBuf,
        #[arg(long = "path")]
        paths: Vec<String>,
        #[arg(long)]
        json: bool,
        #[command(flatten)]
        credentials: Credentials,
    },
    /// Authenticate archive structure or, with --full, all blocks and generations.
    Verify {
        archive: PathBuf,
        #[arg(long)]
        full: bool,
        #[arg(long)]
        json: bool,
        #[command(flatten)]
        credentials: Credentials,
    },
}

pub(super) fn run(command: ProtectCommand, stdout: &mut impl Write) -> Result<()> {
    match command {
        ProtectCommand::Encrypt {
            archive,
            output,
            credentials,
        } => encrypt_archive(&archive, &output, &credentials.read(true)?),
        ProtectCommand::Decrypt {
            archive,
            output,
            credentials,
        } => decrypt_archive(&archive, &output, &credentials.read(false)?),
        ProtectCommand::List {
            archive,
            prefix,
            after,
            limit,
            json,
            credentials,
        } => {
            let source = credentials.unlock(&archive)?;
            QueryCommand::List {
                archive,
                prefix,
                after,
                limit,
                json,
            }
            .execute_source(source, false, stdout)
        }
        ProtectCommand::Read {
            archive,
            path,
            offset,
            length,
            credentials,
        } => {
            let source = credentials.unlock(&archive)?;
            QueryCommand::Read {
                archive,
                path,
                offset,
                length,
            }
            .execute_source(source, false, stdout)
        }
        #[cfg(feature = "intelligence")]
        ProtectCommand::Search { args, credentials } => {
            args.validate_embedded_only()?;
            let source = credentials.unlock(&args.archive)?;
            QueryCommand::Search(args).execute_source(source, false, stdout)
        }
        ProtectCommand::Extract {
            archive,
            output,
            paths,
            json,
            credentials,
        } => {
            let source = credentials.unlock(&archive)?;
            let warnings = extract_from_source(source, &paths, &output, false)?;
            report_extraction(stdout, warnings, json)
        }
        ProtectCommand::Verify {
            archive,
            full,
            json,
            credentials,
        } => {
            let source = credentials.unlock(&archive)?;
            if full {
                source.verify_all_blocks()?;
            }
            QueryCommand::Verify {
                archive,
                structure: !full,
                full,
                json,
            }
            .execute_source(source, false, stdout)
        }
    }
}

#[derive(Subcommand)]
pub(super) enum SignatureCommand {
    /// Generate a new encrypted Ed25519 signing seed.
    Keygen {
        #[arg(long)]
        output: PathBuf,
        #[command(flatten)]
        credentials: Credentials,
    },
    /// Export the raw 32-byte public key for independent pinning.
    PublicKey {
        key: PathBuf,
        #[arg(long)]
        output: PathBuf,
        #[command(flatten)]
        credentials: Credentials,
    },
    /// Sign the exact bytes of a complete archive into a detached signature.
    Sign {
        archive: PathBuf,
        #[arg(long)]
        key: PathBuf,
        #[arg(long)]
        output: PathBuf,
        #[command(flatten)]
        credentials: Credentials,
    },
    /// Verify a signature using an independently trusted public key.
    Verify {
        archive: PathBuf,
        #[arg(long)]
        public_key: PathBuf,
        #[arg(long)]
        signature: PathBuf,
        #[arg(long)]
        json: bool,
    },
}

pub(super) fn run_signature(command: SignatureCommand, stdout: &mut impl Write) -> Result<()> {
    match command {
        SignatureCommand::Keygen {
            output,
            credentials,
        } => signatures::generate_key(&output, &credentials.read(true)?),
        SignatureCommand::PublicKey {
            key,
            output,
            credentials,
        } => signatures::export_public_key(&key, &output, &credentials.read(false)?),
        SignatureCommand::Sign {
            archive,
            key,
            output,
            credentials,
        } => signatures::sign(&archive, &key, &output, &credentials.read(false)?),
        SignatureCommand::Verify {
            archive,
            public_key,
            signature,
            json,
        } => {
            signatures::verify(&archive, &public_key, &signature)?;
            if json {
                write_json(
                    stdout,
                    &json!({"schema_version": 1, "signature_verified": true, "algorithm": "Ed25519"}),
                    false,
                )
            } else {
                writeln!(
                    stdout,
                    "signature verified using the supplied Ed25519 public key"
                )?;
                Ok(())
            }
        }
    }
}
