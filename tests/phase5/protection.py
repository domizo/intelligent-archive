"""Run local §12.2 CLI integration probes with public synthetic fixtures only."""
import argparse
import errno
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import signal
import stat
import struct
import tempfile
import time

from protection_vector import (ARCHIVE_ROLE, BASIC, BLOCK_BYTES, ENVELOPE, HEADER, KEY_ROLE,
                               PUBLIC_KEY, ROOT, SIGNATURE, TAG_BYTES, TEST_PASSWORD, TEST_SEED,
                               Reference, build)
from snapshot import invoke, pack


STDIN = "--passphrase-stdin"
PASSWORD_LINE = TEST_PASSWORD + b"\n"


def protect(cli, verb, archive, *args, password=PASSWORD_LINE, code=0):
    return invoke(cli, "protect", verb, archive, *args, STDIN, input=password, code=code)


def signature(cli, verb, *args, password=PASSWORD_LINE, code=0):
    return invoke(cli, "signature", verb, *args, STDIN, input=password, code=code)


def verify_signature(cli, archive, trusted_key, signed, code=0):
    return invoke(cli, "signature", "verify", archive, "--public-key", trusted_key,
                  "--signature", signed, code=code)


def flip(data, position):
    edited = bytearray(data)
    edited[position] ^= 1
    return edited


def vectors(cli, legacy, work, ref, passed):
    for path, data in build(ref).items():
        assert path.read_bytes() == data, path
    verify_signature(cli, ENVELOPE, PUBLIC_KEY, SIGNATURE)
    plaintext = work / "reference-round-trip.aiarc"
    protect(cli, "decrypt", ENVELOPE, "--output", plaintext)
    assert plaintext.read_bytes() == BASIC.read_bytes()
    assert invoke(legacy, "read", plaintext, "--path", "docs/a.txt").stdout == b"hello\n"
    invoke(legacy, "verify", ENVELOPE, code=4)
    invoke(cli, "verify", ENVELOPE, code=4)
    passed.append("independent encrypted, signature and pinned-key vectors; unchanged 0.1 compatibility")

    test_key = work / "reference-synthetic-test.aiarckey"
    test_key.write_bytes(ref.seal(TEST_SEED, KEY_ROLE, bytes(range(32, 48)), bytes(range(48, 64))))
    public = work / "cli-derived.pub"
    signed = work / "cli-derived.sig"
    signature(cli, "public-key", test_key, "--output", public)
    assert public.read_bytes() == PUBLIC_KEY.read_bytes()
    signature(cli, "sign", ENVELOPE, "--key", test_key, "--output", signed)
    assert signed.read_bytes() == SIGNATURE.read_bytes()
    ref.verify(ENVELOPE.read_bytes(), public.read_bytes(), signed.read_bytes())
    passed.append("independent encrypted seed yields identical deterministic Ed25519 signatures")


def simple_profiles(cli, legacy, work, ref, passed):
    names = ("basic-0.1.aiarc", "preview-1.aiarc", "intelligence-1.aiarc", "snapshot-0.2.aiarc")
    results = {}
    for name in names:
        original = ROOT / "fixtures" / name
        sealed = work / ("encrypted-" + name)
        restored = work / ("decrypted-" + name)
        protect(cli, "encrypt", original, "--output", sealed)
        encoded = sealed.read_bytes()
        assert ref.open(encoded, ARCHIVE_ROLE) == original.read_bytes()
        entries = json.loads(invoke(cli, "list", original, "--json").stdout)["entries"]
        assert entries == json.loads(protect(cli, "list", sealed, "--json").stdout)["entries"]
        path = next(record["path"] for record in entries if record["size"] > 0)
        assert path.encode() not in encoded
        expected = invoke(cli, "read", original, "--path", path).stdout
        assert expected == protect(cli, "read", sealed, "--path", path).stdout
        assert expected[1:3] == protect(cli, "read", sealed, "--path", path,
                                       "--offset", "1", "--length", "2").stdout
        audit = json.loads(protect(cli, "verify", sealed, "--full", "--json").stdout)
        assert audit["verified"] == "full", audit
        extracted = work / ("extracted-" + name)
        receipt = json.loads(protect(cli, "extract", sealed, "--path", path,
                                     "--output", extracted, "--json").stdout)
        assert receipt["extracted"] is True and (extracted / path).read_bytes() == expected
        protect(cli, "decrypt", sealed, "--output", restored)
        assert restored.read_bytes() == original.read_bytes()
        if name != "snapshot-0.2.aiarc":
            invoke(legacy, "verify", restored, "--full")
        results[name] = {"plain_bytes": original.stat().st_size, "protected_bytes": len(encoded)}
    passed.append("Basic, Preview, Intelligence, and Snapshot round trips preserve every original byte")
    passed.append("protected list, single-file/range read, extraction, and full verification match plaintext archives")

    again = work / "another-basic.aiarc"
    protect(cli, "encrypt", BASIC, "--output", again)
    prior = (work / "encrypted-basic-0.1.aiarc").read_bytes()
    other = again.read_bytes()
    assert prior[32:48] != other[32:48] and prior[48:64] != other[48:64]
    assert prior[HEADER.size:] != other[HEADER.size:]
    passed.append("same input and password receive fresh salt, nonce prefix and ciphertext")
    return results


def password_and_header_failures(cli, work, passed):
    for password in (TEST_PASSWORD, TEST_PASSWORD + b"\r\n"):
        protect(cli, "list", ENVELOPE, password=password)
    for data, code in ((b"wrong password\n", 3), (TEST_PASSWORD + b"\nextra\n", 7),
                       (b"\n", 7), (b"\xff\n", 7), (b"p" * 4097 + b"\n", 7)):
        absent = work / "unencrypted-output-must-not-exist.aiarc"
        failed = protect(cli, "decrypt", ENVELOPE, "--output", absent, password=data, code=code)
        assert not absent.exists() and not failed.stdout
    passed.append("explicit passphrase input handles EOF and CRLF and refuses wrong/malformed input")

    body = ENVELOPE.read_bytes()
    oversized = bytearray(body)
    struct.pack_into("<Q", oversized, 24, (1 << 64) - 1)
    cases = ("reserved", flip(body, 18), 3), ("unknown-suite", flip(body, 17), 4), (
        "length", flip(body, 24), 3), ("salt", flip(body, 32), 3), (
        "nonce", flip(body, 48), 3), ("tag", flip(body, len(body) - 1), 3), (
        "truncated", body[:-1], 3), ("extended", body + b"x", 3), ("size-limit", oversized, 6)
    for name, damaged, code in cases:
        candidate = work / (name + ".aiarc")
        candidate.write_bytes(damaged)
        absent = work / (name + "-downstream.aiarc")
        failed = protect(cli, "decrypt", candidate, "--output", absent, code=code)
        assert not absent.exists() and not failed.stdout
        assert candidate.read_bytes() == damaged
    assert list(work.glob(".aiarc-protection-*")) == []
    passed.append("framing, header, AEAD tag, truncation and append failures publish no plaintext")

    ordinary = work / "not-an-archive.txt"
    ordinary.write_bytes(b"ordinary synthetic bytes\n" * 32)
    absent = work / "invalid-source-output.aiarc"
    protect(cli, "encrypt", ordinary, "--output", absent, code=3)
    assert not absent.exists()
    snapshot = ROOT / "fixtures/snapshot-0.2.aiarc"
    interrupted = work / "incomplete-snapshot.aiarc"
    interrupted.write_bytes(snapshot.read_bytes()[:600])
    protect(cli, "encrypt", interrupted, "--output", absent, code=7)
    assert not absent.exists()
    passed.append("sealing refuses invalid inner archives and incomplete snapshot tails")


def no_echo_terminal(cli, work, ref, passed):
    import pty
    import select
    import termios

    output = work / "terminal-encrypted.aiarc"
    pid, channel = pty.fork()
    if pid == 0:
        os.execv(cli, [cli, "protect", "encrypt", BASIC, "--output", output])
    transcript = bytearray()
    deadline = time.monotonic() + 15
    status = None

    def receive(timeout):
        if select.select([channel], [], [], timeout)[0]:
            try:
                packet = os.read(channel, 4096)
            except OSError as error:
                if error.errno != errno.EIO:  # Terminal peer closed on macOS/Linux.
                    raise
                packet = b""
            transcript.extend(packet)
            return bool(packet)
        return True

    try:
        for prompt in (b"Passphrase: ", b"Repeat passphrase: "):
            while prompt not in transcript and time.monotonic() < deadline:
                if not receive(0.05):
                    break
            assert prompt in transcript, transcript
            while termios.tcgetattr(channel)[3] & termios.ECHO and time.monotonic() < deadline:
                time.sleep(0.005)
            assert not termios.tcgetattr(channel)[3] & termios.ECHO
            os.write(channel, PASSWORD_LINE)
        while time.monotonic() < deadline:
            receive(0.05)
            completed, current = os.waitpid(pid, os.WNOHANG)
            if completed:
                status = current
                break
        assert status is not None and os.waitstatus_to_exitcode(status) == 0, transcript
    finally:
        if status is None:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        os.close(channel)
    assert TEST_PASSWORD not in transcript
    assert ref.open(output.read_bytes(), ARCHIVE_ROLE) == BASIC.read_bytes()
    passed.append("terminal passphrase and confirmation disable echo and produce a valid archive")


def invalid_inner_data(cli, work, ref, passed):
    changed = bytes(flip(BASIC.read_bytes(), 64))
    plain = work / "invalid-inner-digest.aiarc"
    plain.write_bytes(changed)
    fresh = work / "must-not-seal-malformed.aiarc"
    protect(cli, "encrypt", plain, "--output", fresh, code=3)
    assert not fresh.exists()

    authenticated = work / "valid-tags-invalid-inner.aiarc"
    encoded = ref.seal(changed, ARCHIVE_ROLE, bytes(range(96, 112)), bytes(range(112, 128)))
    authenticated.write_bytes(encoded)
    assert ref.open(encoded, ARCHIVE_ROLE) == changed
    protect(cli, "list", authenticated)
    protect(cli, "verify", authenticated, "--full", code=3)
    protect(cli, "decrypt", authenticated, "--output", fresh, code=3)
    assert not fresh.exists() and list(work.glob(".aiarc-protection-*")) == []
    passed.append("valid AEAD tags cannot bypass inner content verification or publish an invalid archive")


def partial_authentication(cli, work, ref, passed):
    source = work / "large-source"
    source.mkdir()
    raw = random.Random(46027).randbytes(3 << 20)
    (source / "large.bin").write_bytes(raw)
    plain = work / "large.aiarc"
    pack(cli, source, plain)
    envelope = work / "large-protected.aiarc"
    protect(cli, "encrypt", plain, "--output", envelope)
    encoded = envelope.read_bytes()
    assert ref.open(encoded, ARCHIVE_ROLE) == plain.read_bytes()
    record = BLOCK_BYTES + TAG_BYTES
    block = 5
    position = HEADER.size + block * record
    raw_offset = block * BLOCK_BYTES - 64 + 8
    assert protect(cli, "read", envelope, "--path", "large.bin", "--offset", str(raw_offset),
                   "--length", "64").stdout == raw[raw_offset:raw_offset + 64]

    damaged = work / "damaged-middle.aiarc"
    damaged.write_bytes(flip(encoded, position + 8))
    protect(cli, "list", damaged, "--json")
    near = protect(cli, "read", damaged, "--path", "large.bin", "--offset", "0", "--length", "64")
    assert near.stdout == raw[:64]
    failed = protect(cli, "read", damaged, "--path", "large.bin", "--offset", str(raw_offset),
                     "--length", "64", code=3)
    assert not failed.stdout
    protect(cli, "verify", damaged, "--full", code=3)
    extraction = work / "failed-extraction"
    protect(cli, "extract", damaged, "--output", extraction, code=3)
    assert not extraction.exists()
    passed.append("unaccessed corrupted data blocks permit listing/unrelated reads, and targeted/full reads fail authentication")

    swapped = work / "swapped-blocks.aiarc"
    swapped.write_bytes(encoded[:position] + encoded[position + record:position + 2 * record]
                        + encoded[position:position + record] + encoded[position + 2 * record:])
    protect(cli, "verify", swapped, "--full", code=3)
    absent = work / "swapped-plaintext.aiarc"
    protect(cli, "decrypt", swapped, "--output", absent, code=3)
    assert not absent.exists()
    assert list(work.glob(".aiarc-protection-*")) == []
    passed.append("same-size encrypted block substitution/reordering is detected and publishes no plaintext")
    return {"file_bytes": len(raw), "archive_bytes": plain.stat().st_size,
            "encrypted_bytes": len(encoded), "changed_block_index": block}


def signature_failures(cli, work, ref, passed):
    generated = work / "generated.aiarckey"
    trusted = work / "generated.pub"
    signed = work / "generated.sig"
    signature(cli, "keygen", "--output", generated)
    if os.name == "posix":
        assert stat.S_IMODE(generated.stat().st_mode) & 0o077 == 0
    seed = ref.open(generated.read_bytes(), KEY_ROLE)
    assert len(seed) == 32 and seed != TEST_SEED
    signature(cli, "public-key", generated, "--output", trusted)
    assert len(trusted.read_bytes()) == 32 and trusted.read_bytes() != PUBLIC_KEY.read_bytes()
    signature(cli, "sign", BASIC, "--key", generated, "--output", signed)
    ref.verify(BASIC.read_bytes(), trusted.read_bytes(), signed.read_bytes())
    verify_signature(cli, BASIC, trusted, signed)
    verify_signature(cli, BASIC, PUBLIC_KEY, signed, code=3)
    invoke(cli, "signature", "verify", BASIC, "--signature", signed, code=2)
    passed.append("generated key is encrypted and private; signatures require the correct externally pinned key")

    cases = {"signature": (flip(signed.read_bytes(), 33), 3),
             "version": (flip(signed.read_bytes(), 8), 3),
             "reserved": (flip(signed.read_bytes(), 10), 3),
             "truncated": (signed.read_bytes()[:-1], 3),
             "extended": (signed.read_bytes() + b"x", 3)}
    for name, (edited, code) in cases.items():
        path = work / (name + ".sig")
        path.write_bytes(edited)
        verify_signature(cli, BASIC, trusted, path, code=code)
    for name, edited in (("bit", flip(BASIC.read_bytes(), 64)), ("append", BASIC.read_bytes() + b"x"),
                         ("truncate", BASIC.read_bytes()[:-1])):
        path = work / (name + "-signed-target.aiarc")
        path.write_bytes(edited)
        verify_signature(cli, path, trusted, signed, code=3)
    weak = work / "weak.pub"
    weak.write_bytes(bytes(32))
    verify_signature(cli, BASIC, weak, signed, code=3)
    passed.append("signature and exact signed bytes reject alteration, truncation, append and a weak pin")

    new_pub = work / "must-not-exist.pub"
    new_sig = work / "must-not-exist.sig"
    unwrapped = work / "must-not-exist.aiarc"
    signature(cli, "public-key", generated, "--output", new_pub, password=b"wrong\n", code=3)
    signature(cli, "sign", BASIC, "--key", generated, "--output", new_sig, password=b"wrong\n", code=3)
    protect(cli, "decrypt", generated, "--output", unwrapped, code=4)
    signature(cli, "public-key", ENVELOPE, "--output", new_pub, code=4)
    assert not any(path.exists() for path in (new_pub, new_sig, unwrapped))
    passed.append("wrong key-unlock password and archive/key role confusion cannot publish output")

    frozen = work / "occupied-output"
    original = b"unchanged existing destination\n"
    frozen.write_bytes(original)
    protect(cli, "encrypt", BASIC, "--output", frozen, code=7)
    protect(cli, "decrypt", ENVELOPE, "--output", frozen, code=7)
    signature(cli, "keygen", "--output", frozen, code=7)
    signature(cli, "public-key", generated, "--output", frozen, code=7)
    signature(cli, "sign", BASIC, "--key", generated, "--output", frozen, code=7)
    assert frozen.read_bytes() == original
    passed.append("every output-producing command refuses to replace existing files")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--legacy-cli", type=Path, required=True)
    parser.add_argument("--openssl", default="openssl")
    parser.add_argument("--libsodium", type=Path)
    parser.add_argument("--work-parent", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--tty", action="store_true", help="also test an actual POSIX terminal")
    args = parser.parse_args()
    if not __debug__:
        raise ValueError("run with assertions enabled")
    if args.tty and os.name != "posix":
        parser.error("--tty requires POSIX terminal APIs")
    cli = args.cli.resolve(strict=True)
    legacy = args.legacy_cli.resolve(strict=True)
    ref = Reference(args.openssl, args.libsodium)
    passed = []
    with tempfile.TemporaryDirectory(prefix="aiarc-protection-test-", dir=args.work_parent) as location:
        work = Path(location).resolve()
        vectors(cli, legacy, work, ref, passed)
        sizes = simple_profiles(cli, legacy, work, ref, passed)
        password_and_header_failures(cli, work, passed)
        if args.tty:
            no_echo_terminal(cli, work, ref, passed)
        invalid_inner_data(cli, work, ref, passed)
        range_case = partial_authentication(cli, work, ref, passed)
        signature_failures(cli, work, ref, passed)
    result = {"platform": platform.platform(), "cli_sha256": sha256(cli.read_bytes()).hexdigest(),
              "previous_cli_sha256": sha256(legacy.read_bytes()).hexdigest(), "checks_passed": len(passed),
              "verified": passed, "profile_sizes": sizes, "partial_authentication": range_case,
              "posix_terminal_tested": args.tty}
    rendered = json.dumps(result, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as output:
            output.write(rendered)
    print(rendered, end="")


if __name__ == "__main__":
    main()
