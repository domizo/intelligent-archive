//! Local, independently authenticated blocks for the AIARC 0.3 envelope.

use crate::fsutil::{Output, stage_file};
use crate::{Error, LocalFile, ReadAt, Result, validate_complete_archive};
use aiarc_format::{HEADER_LEN, MAX_ARCHIVE};
use argon2::{Algorithm, Argon2, Block, Params, Version};
use chacha20poly1305::{AeadInPlace, KeyInit, Tag, XChaCha20Poly1305, XNonce};
use std::fs::File;
use std::io::{self, Write};
use std::path::Path;
use std::sync::{Mutex, MutexGuard};
use zeroize::{Zeroize, Zeroizing};

const ENVELOPE_HEADER_LEN: usize = 96;
const ENVELOPE_PREFIX: &[u8; 12] = b"AIARC\r\n\x1a\0\0\x03\0";
const SUITE: u8 = 1;
const BLOCK_LEN: u64 = 256 << 10;
const TAG_LEN: usize = 16;
const MAX_PASSPHRASE: usize = 4096;
const ARGON2_MEMORY_KIB: u32 = 65_536;

#[derive(Clone, Copy)]
#[repr(u8)]
enum Purpose {
    Archive = 1,
    SigningSeed = 2,
}

impl Purpose {
    fn context(self) -> &'static str {
        match self {
            Self::Archive => "Intelligent Archive v0.3 archive encryption key",
            Self::SigningSeed => "Intelligent Archive v0.3 signing seed encryption key",
        }
    }

    fn validate_length(self, len: u64) -> Result<()> {
        match self {
            Self::Archive if len < HEADER_LEN as u64 => {
                Err(Error::Invalid("encrypted archive plaintext size"))
            }
            Self::Archive if len > MAX_ARCHIVE => {
                Err(Error::Limit("encrypted archive plaintext bytes"))
            }
            Self::SigningSeed if len != 32 => Err(Error::Invalid("signing seed plaintext size")),
            _ => Ok(()),
        }
    }
}

struct Header {
    bytes: [u8; ENVELOPE_HEADER_LEN],
    plaintext_len: u64,
    purpose: Purpose,
}

fn ciphertext_len(plaintext_len: u64) -> u64 {
    ENVELOPE_HEADER_LEN as u64 + plaintext_len + plaintext_len.div_ceil(BLOCK_LEN) * TAG_LEN as u64
}

/// Recognize the envelope version. Opening it validates all fields and the purpose.
pub fn is_encrypted_header(header: &[u8; HEADER_LEN]) -> bool {
    header.starts_with(ENVELOPE_PREFIX)
}

impl Header {
    fn new(plaintext_len: u64, purpose: Purpose) -> Result<Self> {
        purpose.validate_length(plaintext_len)?;
        let mut bytes = [0; ENVELOPE_HEADER_LEN];
        bytes[..12].copy_from_slice(ENVELOPE_PREFIX);
        bytes[12..16].copy_from_slice(&(ENVELOPE_HEADER_LEN as u32).to_le_bytes());
        bytes[16] = purpose as u8;
        bytes[17] = SUITE;
        bytes[24..32].copy_from_slice(&plaintext_len.to_le_bytes());
        getrandom::fill(&mut bytes[32..64])
            .map_err(|error| io::Error::other(format!("OS entropy unavailable: {error}")))?;
        Ok(Self {
            bytes,
            plaintext_len,
            purpose,
        })
    }

    fn read(source: &impl ReadAt, purpose: Purpose) -> Result<Self> {
        let size = source.len()?;
        if size < ENVELOPE_HEADER_LEN as u64 {
            return Err(Error::Invalid("truncated encrypted envelope header"));
        }
        if size > ciphertext_len(MAX_ARCHIVE) {
            return Err(Error::Limit("encrypted archive ciphertext bytes"));
        }
        let mut bytes = [0; ENVELOPE_HEADER_LEN];
        source.read_exact_at(0, &mut bytes)?;
        if !bytes.starts_with(ENVELOPE_PREFIX) {
            return Err(Error::Unsupported("encrypted envelope format version"));
        }
        if bytes[12..16] != (ENVELOPE_HEADER_LEN as u32).to_le_bytes()
            || bytes[18..24] != [0; 6]
            || bytes[64..96] != [0; 32]
        {
            return Err(Error::Invalid(
                "encrypted envelope length or reserved fields",
            ));
        }
        if bytes[16] != purpose as u8 || bytes[17] != SUITE {
            return Err(Error::Unsupported("encrypted envelope purpose or suite"));
        }
        let plaintext_len = u64::from_le_bytes(bytes[24..32].try_into().expect("fixed wire field"));
        purpose.validate_length(plaintext_len)?;
        if size != ciphertext_len(plaintext_len) {
            return Err(Error::Invalid("encrypted envelope ciphertext length"));
        }
        source.check_identity()?;
        Ok(Self {
            bytes,
            plaintext_len,
            purpose,
        })
    }

    fn cipher(&self, passphrase: &[u8]) -> Result<XChaCha20Poly1305> {
        if passphrase.is_empty() || passphrase.len() > MAX_PASSPHRASE {
            return Err(Error::Policy("passphrase must contain 1 to 4096 bytes"));
        }
        let params = Params::new(ARGON2_MEMORY_KIB, 3, 4, Some(32))
            .expect("fixed Argon2id suite parameters");
        let mut root_key = Zeroizing::new([0u8; 32]);
        {
            // The 64 MiB Argon2 workspace contains key material. Own the buffer
            // explicitly so it is cleared on failure and before it is freed.
            let mut memory = Zeroizing::new(Vec::<Block>::new());
            memory
                .try_reserve_exact(ARGON2_MEMORY_KIB as usize)
                .map_err(|_| Error::Limit("Argon2id work memory"))?;
            memory.resize(ARGON2_MEMORY_KIB as usize, Block::default());
            Argon2::new(Algorithm::Argon2id, Version::V0x13, params)
                .hash_password_into_with_memory(
                    passphrase,
                    &self.bytes[32..48],
                    root_key.as_mut(),
                    memory.as_mut_slice(),
                )
                .map_err(|_| Error::Policy("Argon2id key derivation failed"))?;
        }
        let mut derive = Zeroizing::new(blake3::Hasher::new_derive_key(self.purpose.context()));
        derive.update(root_key.as_ref());
        let key = Zeroizing::new(derive.finalize());
        Ok(XChaCha20Poly1305::new_from_slice(key.as_bytes()).expect("fixed AEAD key length"))
    }

    fn blocks(&self) -> u64 {
        self.plaintext_len.div_ceil(BLOCK_LEN)
    }

    fn block_len(&self, index: u64) -> usize {
        (self.plaintext_len - index * BLOCK_LEN).min(BLOCK_LEN) as usize
    }

    fn block_inputs(&self, index: u64) -> (XNonce, [u8; ENVELOPE_HEADER_LEN + 8]) {
        let counter = index.to_le_bytes();
        let mut nonce = [0; 24];
        nonce[..16].copy_from_slice(&self.bytes[48..64]);
        nonce[16..].copy_from_slice(&counter);
        let mut aad = [0; ENVELOPE_HEADER_LEN + 8];
        aad[..ENVELOPE_HEADER_LEN].copy_from_slice(&self.bytes);
        aad[ENVELOPE_HEADER_LEN..].copy_from_slice(&counter);
        (XNonce::from(nonce), aad)
    }
}

struct CachedBlock {
    index: Option<u64>,
    bytes: Zeroizing<Vec<u8>>,
}

/// Random-access plaintext view over an authenticated envelope, with one cached block.
pub struct EncryptedSource<R: ReadAt> {
    source: R,
    header: Header,
    cipher: XChaCha20Poly1305,
    cache: Mutex<CachedBlock>,
}

impl<R: ReadAt> EncryptedSource<R> {
    /// Authenticate block zero before returning a plaintext view.
    pub fn open(source: R, passphrase: &[u8]) -> Result<Self> {
        Self::open_with_purpose(source, passphrase, Purpose::Archive)
    }

    fn open_with_purpose(source: R, passphrase: &[u8], purpose: Purpose) -> Result<Self> {
        let header = Header::read(&source, purpose)?;
        let cipher = header.cipher(passphrase)?;
        Self::authenticate(source, header, cipher)
    }

    fn authenticate(source: R, header: Header, cipher: XChaCha20Poly1305) -> Result<Self> {
        let bytes = Zeroizing::new(vec![0; header.block_len(0) + TAG_LEN]);
        let encrypted = Self {
            source,
            header,
            cipher,
            cache: Mutex::new(CachedBlock { index: None, bytes }),
        };
        {
            let mut cache = encrypted.lock_cache()?;
            encrypted.read_block(0, &mut cache)?;
        }
        encrypted.check_identity()?;
        Ok(encrypted)
    }

    fn lock_cache(&self) -> Result<MutexGuard<'_, CachedBlock>> {
        self.cache
            .lock()
            .map_err(|_| Error::Policy("encrypted block cache unavailable"))
    }

    fn read_block<'a>(&self, index: u64, cache: &'a mut CachedBlock) -> Result<&'a [u8]> {
        let len = self.header.block_len(index);
        if cache.index != Some(index) {
            cache.index = None;
            cache.bytes.as_mut_slice().zeroize();
            let physical = ENVELOPE_HEADER_LEN as u64 + index * (BLOCK_LEN + TAG_LEN as u64);
            let record = &mut cache.bytes[..len + TAG_LEN];
            self.source.read_exact_at(physical, record)?;
            let (ciphertext, tag) = record.split_at_mut(len);
            let tag: [u8; TAG_LEN] = (*tag).try_into().expect("fixed AEAD tag length");
            let (nonce, aad) = self.header.block_inputs(index);
            self.cipher
                .decrypt_in_place_detached(&nonce, &aad, ciphertext, &Tag::from(tag))
                .map_err(|_| Error::Authentication)?;
            cache.index = Some(index);
        }
        Ok(&cache.bytes[..len])
    }

    fn read_plaintext(&self, mut offset: u64, mut output: &mut [u8]) -> Result<()> {
        self.check_identity()?;
        if offset
            .checked_add(output.len() as u64)
            .is_none_or(|end| end > self.header.plaintext_len)
        {
            return Err(Error::Invalid("encrypted plaintext read range"));
        }
        let mut cache = self.lock_cache()?;
        while !output.is_empty() {
            let block = self.read_block(offset / BLOCK_LEN, &mut cache)?;
            let from = (offset % BLOCK_LEN) as usize;
            let count = output.len().min(block.len() - from);
            output[..count].copy_from_slice(&block[from..from + count]);
            output = &mut output[count..];
            offset += count as u64;
        }
        self.check_identity()
    }

    fn for_each_block(&self, mut consume: impl FnMut(&[u8]) -> Result<()>) -> Result<()> {
        self.check_identity()?;
        let mut cache = self.lock_cache()?;
        // Full verification and materialization re-read every ciphertext record.
        cache.index = None;
        for index in 0..self.header.blocks() {
            consume(self.read_block(index, &mut cache)?)?;
        }
        self.check_identity()
    }

    /// Authenticate every record, including any plaintext ranges unused by an inner reader.
    pub fn verify_all_blocks(&self) -> Result<()> {
        self.for_each_block(|_| Ok(()))
    }
}

impl<R: ReadAt> ReadAt for EncryptedSource<R> {
    fn before_chunk(&self, chunk: &crate::ChunkRecord, cache_hit: bool) -> Result<()> {
        self.source.before_chunk(chunk, cache_hit)
    }

    fn len(&self) -> Result<u64> {
        self.check_identity()?;
        Ok(self.header.plaintext_len)
    }

    fn read_exact_at(&self, offset: u64, output: &mut [u8]) -> Result<()> {
        let result = self.read_plaintext(offset, output);
        if result.is_err() {
            output.zeroize();
        }
        result
    }

    fn check_identity(&self) -> Result<()> {
        self.source.check_identity()
    }
}

pub(crate) fn check_archive_envelope(source: &impl ReadAt) -> Result<()> {
    Header::read(source, Purpose::Archive).map(|_| ())
}

fn write_envelope(
    output: &mut impl Write,
    header: &Header,
    cipher: &XChaCha20Poly1305,
    mut read: impl FnMut(u64, &mut [u8]) -> Result<()>,
) -> Result<()> {
    let mut buffer = Zeroizing::new(vec![0; header.block_len(0)]);
    output.write_all(&header.bytes)?;
    for index in 0..header.blocks() {
        let block = &mut buffer[..header.block_len(index)];
        read(index * BLOCK_LEN, block)?;
        let (nonce, aad) = header.block_inputs(index);
        let tag = cipher
            .encrypt_in_place_detached(&nonce, &aad, block)
            .map_err(|_| Error::Policy("encrypted block write failed"))?;
        output.write_all(block)?;
        output.write_all(&tag)?;
    }
    Ok(())
}

fn staged_source(file: &File) -> Result<LocalFile> {
    // Verify via the same handle after writing and before the staging name is published.
    file.sync_all()?;
    LocalFile::from_file(file.try_clone()?)
}

/// Encrypt a complete local archive into a fresh output.
pub fn encrypt_archive(input: &Path, output: &Path, passphrase: &[u8]) -> Result<()> {
    let output = Output::new(output)?;
    let source = LocalFile::open_stable(input)?;
    let header = Header::new(source.len()?, Purpose::Archive)?;
    validate_complete_archive(&source, false)?;
    let cipher = header.cipher(passphrase)?;
    stage_file(&output, |file| {
        write_envelope(file, &header, &cipher, |offset, block| {
            source.read_exact_at(offset, block)
        })?;
        let staged = staged_source(file)?;
        let staged_header = Header::read(&staged, Purpose::Archive)?;
        let verified = EncryptedSource::authenticate(staged, staged_header, cipher)?;
        verified.verify_all_blocks()?;
        validate_complete_archive(&verified, true)?;
        source.check_identity()
    })
}

/// Authenticate and decrypt an archive into a fresh output.
pub fn decrypt_archive(input: &Path, output: &Path, passphrase: &[u8]) -> Result<()> {
    let output = Output::new(output)?;
    let source = EncryptedSource::open(LocalFile::open_stable(input)?, passphrase)?;
    validate_complete_archive(&source, false)?;
    crate::plaintext_stage::stage(&output, |file| {
        source.for_each_block(|bytes| Ok(file.write_all(bytes)?))?;
        validate_complete_archive(&staged_source(file)?, true)?;
        source.check_identity()
    })
}

/// Store an Ed25519 seed only in an envelope reserved for signing keys.
pub fn encrypt_signing_seed(seed: &[u8; 32], output: &Path, passphrase: &[u8]) -> Result<()> {
    let output = Output::new(output)?;
    let header = Header::new(seed.len() as u64, Purpose::SigningSeed)?;
    let cipher = header.cipher(passphrase)?;
    stage_file(&output, |file| {
        write_envelope(file, &header, &cipher, |_, block| {
            block.copy_from_slice(seed);
            Ok(())
        })
    })
}

/// Read a purpose-bound Ed25519 seed and clear the returned storage on drop.
pub fn decrypt_signing_seed(input: &Path, passphrase: &[u8]) -> Result<Zeroizing<[u8; 32]>> {
    let source = EncryptedSource::open_with_purpose(
        LocalFile::open_stable(input)?,
        passphrase,
        Purpose::SigningSeed,
    )?;
    let mut seed = Zeroizing::new([0u8; 32]);
    source.read_exact_at(0, seed.as_mut())?;
    Ok(seed)
}
