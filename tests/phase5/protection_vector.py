"""Independently assemble 0.3/Ed25519 vectors from public synthetic test inputs.

Requires Python blake3, OpenSSL with Argon2id support and libsodium. The
password and signing seed are intentionally public. Never use them for data
protection, and do not pass real secrets to this reference program.
"""
import argparse
import ctypes
from ctypes.util import find_library
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess

from blake3 import blake3


ROOT = Path(__file__).resolve().parents[2]
BASIC = ROOT / "fixtures/basic-0.1.aiarc"
ENVELOPE = ROOT / "fixtures/protection-0.3-basic.aiarc"
SIGNATURE = ROOT / "fixtures/protection-v1-test.sig"
PUBLIC_KEY = ROOT / "fixtures/protection-v1-test.pub"
TEST_PASSWORD = "Public vector · テスト".encode()
TEST_SEED = bytes(range(64, 96))
ARCHIVE_ROLE, KEY_ROLE = 1, 2
CONTEXTS = {ARCHIVE_ROLE: "Intelligent Archive v0.3 archive encryption key",
            KEY_ROLE: "Intelligent Archive v0.3 signing seed encryption key"}
SIGN_CONTEXT = "Intelligent Archive detached signature v1"
HEADER = struct.Struct("<8sHHIBB6sQ16s16s32s")
SIGN_HEADER = struct.pack("<8sH6s", b"AIARCSIG", 1, bytes(6))
BLOCK_BYTES = 256 << 10
TAG_BYTES = 16


class Reference:
    def __init__(self, openssl="openssl", sodium=None):
        self.openssl = openssl
        lib_path = sodium or find_library("sodium")
        if not lib_path:
            raise RuntimeError("libsodium not found; use --libsodium PATH")
        self.lib = ctypes.CDLL(str(lib_path))
        ptr = ctypes.c_void_p
        n = ctypes.c_ulonglong
        count = ctypes.POINTER(n)
        signatures = {
            "sodium_init": [],
            "crypto_aead_xchacha20poly1305_ietf_encrypt": [ptr, count, ptr, n, ptr, n, ptr, ptr, ptr],
            "crypto_aead_xchacha20poly1305_ietf_decrypt": [ptr, count, ptr, ptr, n, ptr, n, ptr, ptr],
            "crypto_sign_ed25519_seed_keypair": [ptr, ptr, ptr],
            "crypto_sign_ed25519_detached": [ptr, count, ptr, n, ptr],
            "crypto_sign_ed25519_verify_detached": [ptr, ptr, n, ptr],
        }
        for name, args in signatures.items():
            fn = getattr(self.lib, name)
            fn.argtypes = args
            fn.restype = ctypes.c_int
        if self.lib.sodium_init() < 0:
            raise RuntimeError("libsodium initialization failed")

    def key(self, role, salt):
        # The only password sent to the test-only OpenSSL process is public.
        result = subprocess.run(
            [self.openssl, "kdf", "-binary", "-keylen", "32",
             "-kdfopt", "hexpass:" + TEST_PASSWORD.hex(), "-kdfopt", "hexsalt:" + salt.hex(),
             "-kdfopt", "iter:3", "-kdfopt", "memcost:65536", "-kdfopt", "lanes:4",
             "-kdfopt", "threads:1", "-kdfopt", "version:19", "ARGON2ID"],
            capture_output=True, check=True, timeout=60)
        if len(result.stdout) != 32:
            raise ValueError("Argon2id returned an unexpected key length")
        return blake3(result.stdout, derive_key_context=CONTEXTS[role]).digest()

    def seal(self, payload, role, salt, nonce_prefix):
        header = HEADER.pack(b"AIARC\r\n\x1a", 0, 3, HEADER.size, role, 1, bytes(6), len(payload),
                             salt, nonce_prefix, bytes(32))
        key = self.key(role, salt)
        output = bytearray(header)
        for index, start in enumerate(range(0, len(payload), BLOCK_BYTES)):
            plain = payload[start:start + BLOCK_BYTES]
            seq = struct.pack("<Q", index)
            aad = header + seq
            buffer = ctypes.create_string_buffer(len(plain) + TAG_BYTES)
            n = ctypes.c_ulonglong()
            code = self.lib.crypto_aead_xchacha20poly1305_ietf_encrypt(
                buffer, ctypes.byref(n), plain, len(plain), aad, len(aad), None, nonce_prefix + seq, key)
            if code or n.value != len(buffer):
                raise ValueError("reference block encryption failed")
            output.extend(buffer.raw)
        return bytes(output)

    def open(self, encoded, expected_role):
        header = encoded[:HEADER.size]
        magic, major, minor, size, role, suite, zero1, length, salt, nonce, zero2 = HEADER.unpack(header)
        if ((magic, major, minor, size, role, suite, zero1, zero2) != (
                b"AIARC\r\n\x1a", 0, 3, HEADER.size, expected_role, 1, bytes(6), bytes(32))):
            raise ValueError("unexpected 0.3 envelope header")
        blocks = (length + BLOCK_BYTES - 1) // BLOCK_BYTES
        if length + blocks * TAG_BYTES + HEADER.size != len(encoded):
            raise ValueError("unexpected 0.3 envelope length")
        key = self.key(role, salt)
        output = bytearray()
        for index in range(blocks):
            start = HEADER.size + index * (BLOCK_BYTES + TAG_BYTES)
            available = min(length - len(output), BLOCK_BYTES)
            encrypted = encoded[start:start + available + TAG_BYTES]
            seq = struct.pack("<Q", index)
            aad = header + seq
            buffer = ctypes.create_string_buffer(available)
            n = ctypes.c_ulonglong()
            code = self.lib.crypto_aead_xchacha20poly1305_ietf_decrypt(
                buffer, ctypes.byref(n), None, encrypted, len(encrypted), aad, len(aad), nonce + seq, key)
            if code or n.value != available:
                raise ValueError("reference block authentication failed")
            output.extend(buffer.raw)
        return bytes(output)

    def sign(self, data):
        public, secret = ctypes.create_string_buffer(32), ctypes.create_string_buffer(64)
        if self.lib.crypto_sign_ed25519_seed_keypair(public, secret, TEST_SEED):
            raise ValueError("reference test key derivation failed")
        digest = blake3(data, derive_key_context=SIGN_CONTEXT).digest()
        signature = ctypes.create_string_buffer(64)
        n = ctypes.c_ulonglong()
        if self.lib.crypto_sign_ed25519_detached(signature, ctypes.byref(n), digest, len(digest), secret):
            raise ValueError("reference signing failed")
        if n.value != len(signature):
            raise ValueError("reference signing produced an invalid length")
        return public.raw, SIGN_HEADER + signature.raw

    def verify(self, data, public, signature):
        digest = blake3(data, derive_key_context=SIGN_CONTEXT).digest()
        if len(public) != 32 or len(signature) != 80 or signature[:16] != SIGN_HEADER:
            raise ValueError("invalid reference signature/public-key encoding")
        if self.lib.crypto_sign_ed25519_verify_detached(signature[16:], digest, len(digest), public):
            raise ValueError("reference signature verification failed")


def build(reference):
    envelope = reference.seal(BASIC.read_bytes(), ARCHIVE_ROLE, bytes(range(16)), bytes(range(16, 32)))
    public, signature = reference.sign(envelope)
    return {ENVELOPE: envelope, SIGNATURE: signature, PUBLIC_KEY: public}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openssl", default="openssl")
    parser.add_argument("--libsodium", type=Path)
    parser.add_argument("--create", action="store_true", help="exclusively create the vectors")
    args = parser.parse_args()
    ref = Reference(args.openssl, args.libsodium)
    vectors = build(ref)
    if args.create:
        for path, data in vectors.items():
            with path.open("xb") as output:
                output.write(data)
    for path, data in vectors.items():
        if path.read_bytes() != data:
            raise ValueError(f"fixed vector differs from independent reconstruction: {path.name}")
    if ref.open(vectors[ENVELOPE], ARCHIVE_ROLE) != BASIC.read_bytes():
        raise ValueError("reference decryption differs from the Basic fixture")
    ref.verify(vectors[ENVELOPE], vectors[PUBLIC_KEY], vectors[SIGNATURE])
    print(json.dumps({path.name: {"bytes": len(data), "sha256": sha256(data).hexdigest()}
                      for path, data in vectors.items()}, indent=2))


if __name__ == "__main__":
    main()
