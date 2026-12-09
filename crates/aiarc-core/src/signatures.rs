//! Detached Ed25519 signatures using public keys pinned outside the archive.

use crate::fsutil::{Output, stage_file};
use crate::protection::{
    check_archive_envelope, decrypt_signing_seed, encrypt_signing_seed, is_encrypted_header,
};
use crate::{Error, LocalFile, ReadAt, Result, validate_complete_archive};
use curve25519_dalek::edwards::CompressedEdwardsY;
use ed25519_dalek::{Signature, Signer, SigningKey, VerifyingKey};
use std::io::{self, Write};
use std::path::Path;
use zeroize::Zeroizing;

const SIGNATURE_CONTEXT: &str = "Intelligent Archive detached signature v1";
const SIGNATURE_HEADER: [u8; 16] = *b"AIARCSIG\x01\x00\x00\x00\x00\x00\x00\x00";
const SIGNATURE_LEN: usize = 80;
const PUBLIC_KEY_LEN: usize = 32;
const BUFFER_BYTES: usize = 1 << 20;

fn read_fixed<const N: usize>(path: &Path, size_error: &'static str) -> Result<[u8; N]> {
    let source = LocalFile::open_stable(path)?;
    if source.len()? != N as u64 {
        return Err(Error::Invalid(size_error));
    }
    let mut bytes = [0; N];
    source.read_exact_at(0, &mut bytes)?;
    source.check_identity()?;
    Ok(bytes)
}

fn verifying_key(bytes: &[u8; PUBLIC_KEY_LEN]) -> Result<VerifyingKey> {
    CompressedEdwardsY(*bytes)
        .decompress_nist_full()
        .map(VerifyingKey::from)
        .ok_or(Error::Invalid("invalid or weak Ed25519 public key"))
}

fn signing_key(path: &Path, passphrase: &[u8]) -> Result<SigningKey> {
    let seed = decrypt_signing_seed(path, passphrase)?;
    Ok(SigningKey::from_bytes(&seed))
}

fn validate_signable(source: &impl ReadAt, full: bool) -> Result<()> {
    let mut header = [0; aiarc_format::HEADER_LEN];
    if source.len()? >= header.len() as u64 {
        source.read_exact_at(0, &mut header)?;
        if is_encrypted_header(&header) {
            return check_archive_envelope(source);
        }
    }
    validate_complete_archive(source, full)
}

fn signature_digest(source: &impl ReadAt) -> Result<Zeroizing<blake3::Hash>> {
    let length = source.len()?;
    let mut hasher = Zeroizing::new(blake3::Hasher::new_derive_key(SIGNATURE_CONTEXT));
    let mut buffer = Zeroizing::new(vec![0; BUFFER_BYTES]);
    let mut offset = 0;
    while offset < length {
        let count = (length - offset).min(BUFFER_BYTES as u64) as usize;
        source.read_exact_at(offset, &mut buffer[..count])?;
        hasher.update(&buffer[..count]);
        offset += count as u64;
    }
    source.check_identity()?;
    Ok(Zeroizing::new(hasher.finalize()))
}

/// Generate a fresh Ed25519 seed and publish its passphrase-encrypted file.
pub fn generate_key(output: &Path, passphrase: &[u8]) -> Result<()> {
    let mut seed = Zeroizing::new([0; 32]);
    getrandom::fill(seed.as_mut()).map_err(io::Error::other)?;
    encrypt_signing_seed(&seed, output, passphrase)
}

/// Publish the 32-byte public key for trust distribution through a separate channel.
pub fn export_public_key(private: &Path, output: &Path, passphrase: &[u8]) -> Result<()> {
    let target = Output::new(output)?;
    let public = signing_key(private, passphrase)?.verifying_key();
    stage_file(&target, |file| {
        file.write_all(public.as_bytes())?;
        Ok(())
    })
}

/// Verify that the archive is complete and publish a detached signature over every byte.
pub fn sign(archive: &Path, private: &Path, output: &Path, passphrase: &[u8]) -> Result<()> {
    let target = Output::new(output)?;
    let source = LocalFile::open_stable(archive)?;
    validate_signable(&source, true)?;
    let digest = signature_digest(&source)?;
    let signature = signing_key(private, passphrase)?
        .try_sign(digest.as_bytes())
        .map_err(|_| Error::Invalid("Ed25519 signing failed"))?;
    stage_file(&target, |file| {
        file.write_all(&SIGNATURE_HEADER)?;
        file.write_all(&signature.to_bytes())?;
        source.check_identity()
    })
}

/// Verify the archive bytes against a detached signature and a caller-pinned public key.
pub fn verify(archive: &Path, public: &Path, signature: &Path) -> Result<()> {
    let key = verifying_key(&read_fixed(public, "Ed25519 public key length")?)?;
    let record = read_fixed::<SIGNATURE_LEN>(signature, "detached signature length")?;
    if !record.starts_with(&SIGNATURE_HEADER) {
        return Err(Error::Invalid("detached signature header"));
    }
    let signature = Signature::from_slice(&record[SIGNATURE_HEADER.len()..])
        .map_err(|_| Error::Invalid("detached signature encoding"))?;
    let source = LocalFile::open_stable(archive)?;
    validate_signable(&source, false)?;
    let digest = signature_digest(&source)?;
    key.verify_strict(digest.as_bytes(), &signature)
        .map_err(|_| Error::Invalid("detached signature verification failed"))?;
    source.check_identity()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::MemorySource;

    #[test]
    fn pinned_public_key_must_be_in_the_prime_order_subgroup() {
        let signing_key = SigningKey::from_bytes(&[37; 32]);
        let public = signing_key.verifying_key();
        assert_eq!(verifying_key(public.as_bytes()).unwrap(), public);

        let small_order_bytes = [0; PUBLIC_KEY_LEN];
        assert!(verifying_key(&small_order_bytes).is_err());
        let small_order = VerifyingKey::from_bytes(&small_order_bytes).unwrap();
        let mixed = public.to_edwards() + small_order.to_edwards();
        assert!(verifying_key(mixed.compress().as_bytes()).is_err());

        let mut identity = [0; PUBLIC_KEY_LEN];
        identity[0] = 1;
        assert!(verifying_key(&identity).is_err());
        identity[31] = 0x80;
        assert!(verifying_key(&identity).is_err());
    }

    #[test]
    fn signature_digest_streams_the_domain_separated_archive_bytes() {
        let archive = vec![42; BUFFER_BYTES + 31];
        let expected = blake3::derive_key(SIGNATURE_CONTEXT, &archive);
        assert_eq!(
            signature_digest(&MemorySource(archive)).unwrap().as_bytes(),
            &expected
        );
    }
}
