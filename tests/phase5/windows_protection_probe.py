"""Offline §12.2 native AMD64/NTFS verification with synthetic inputs."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile

# Public interoperability test data, never a user credential.
VECTOR_LINE = "Public vector · テスト\n".encode("utf-8")
BLOCK, TAG, HEADER = 262144, 16, 96


def call(cli, *args, password=None, code=0):
    cmd = [cli, *args]
    if password is not None:
        cmd.append("--passphrase-stdin")
    result = subprocess.run(cmd, capture_output=True, input=password, timeout=180)
    if result.returncode != code:
        operation = f"{args[0]} {args[1]}" if args[0] in ("protect", "signature") else args[0]
        raise RuntimeError(f"{cli.name} {operation} returned {result.returncode}, expected {code}")
    if code and result.stdout:
        raise RuntimeError("rejected operation unexpectedly emitted stdout")
    return result.stdout


def protect(cli, verb, archive, *args, password=VECTOR_LINE, code=0):
    return call(cli, "protect", verb, archive, *args, password=password, code=code)


def check_sig(cli, archive, signature, pin, code=0):
    return call(cli, "signature", "verify", archive, "--signature", signature,
                "--public-key", pin, code=code)


def digest(path):
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def flipped(data, offset):
    out = bytearray(data)
    out[offset] ^= 1
    return out


def check_fixture(cli, legacy, fixtures, work):
    archived = fixtures / "protection-0.3-basic.aiarc"
    expected = fixtures / "basic-0.1.aiarc"
    check_sig(cli, archived, fixtures / "protection-v1-test.sig", fixtures / "protection-v1-test.pub")
    assert json.loads(protect(cli, "verify", archived, "--full", "--json"))["verified"] == "full"
    assert protect(cli, "read", archived, "--path", "docs/a.txt") == b"hello\n"
    assert protect(cli, "read", archived, "--path", "docs/a.txt", "--offset", "1", "--length", "3") == b"ell"
    plaintext = work / "vector-decrypted.aiarc"
    protect(cli, "decrypt", archived, "--output", plaintext)
    assert plaintext.read_bytes() == expected.read_bytes()
    assert json.loads(call(legacy, "verify", plaintext, "--full", "--json"))["verified"] == "full"
    assert call(legacy, "read", plaintext, "--path", "docs/a.txt") == b"hello\n"
    call(legacy, "verify", archived, code=4)
    return {"legacy_full": True, "legacy_bytes_match": True, "signature_verified": True,
            "sealed_full": True, "range_matched": True, "restored_sha256": digest(plaintext)}


def rejects(cli, fixtures, mac_sig, mac_pin, work):
    folder = work / "negative"
    folder.mkdir()
    source_dir = folder / "source"
    source_dir.mkdir()
    raw = random.Random(68376).randbytes(4 * BLOCK)
    (source_dir / "random.bin").write_bytes(raw)
    basic, archive = folder / "large.aiarc", folder / "large-sealed.aiarc"
    call(cli, "pack", source_dir, "--output", basic)
    protect(cli, "encrypt", basic, "--output", archive)
    encoded = archive.read_bytes()
    assert struct.unpack_from("<Q", encoded, 24)[0] == basic.stat().st_size
    record = BLOCK + TAG
    assert len(encoded) > HEADER + 3 * record
    absent = folder / "unpublished.aiarc"

    def rejected(path, pwd=VECTOR_LINE):
        protect(cli, "decrypt", path, "--output", absent, code=3, password=pwd)
        assert not absent.exists() and not list(folder.glob(".aiarc-protection-*"))

    rejected(archive, b"deliberately wrong test value\n")
    # Preserve the first ciphertext, nonce and tag, and keep framing length consistent.
    # Only the encoded inner length in the first record's AAD changes.
    aad = bytearray(encoded[:-TAG] + b"x" + encoded[-TAG:])
    struct.pack_into("<Q", aad, 24, basic.stat().st_size + 1)
    i = HEADER + record
    mutations = {"changed_aad": aad, "changed_tag": flipped(encoded, -1),
                 "truncated": encoded[:-1], "trailing_byte": encoded + b"x",
                 "reordered": encoded[:i] + encoded[i + record:i + 2 * record]
                              + encoded[i:i + record] + encoded[i + 2 * record:]}
    for name, data in mutations.items():
        candidate = folder / (name + ".aiarc")
        candidate.write_bytes(data)
        rejected(candidate)
    vec = fixtures / "protection-0.3-basic.aiarc"
    pub = fixtures / "protection-v1-test.pub"
    sig = fixtures / "protection-v1-test.sig"
    check_sig(cli, vec, sig, mac_pin, code=3)
    check_sig(cli, vec, mac_sig, mac_pin, code=3)
    bad = folder / "changed.sig"
    bad.write_bytes(flipped(sig.read_bytes(), 33))
    check_sig(cli, vec, bad, pub, code=3)
    short = folder / "short.sig"
    short.write_bytes(sig.read_bytes()[:-1])
    check_sig(cli, vec, short, pub, code=3)
    return {"wrong_passphrase": 3, "corrupt_envelopes": {name: 3 for name in mutations},
            "wrong_pin": 3, "wrong_target": 3, "altered_signature": 3,
            "truncated_signature": 3, "plaintext_never_published": True}


def no_clobber(cli, basic, sealed, key, password, work):
    dest = work / "existing"
    sentinel = b"preserve the pre-existing destination"
    dest.write_bytes(sentinel)
    protect(cli, "encrypt", basic, "--output", dest, code=7)
    protect(cli, "decrypt", sealed, "--output", dest, code=7)
    call(cli, "signature", "keygen", "--output", dest, password=password, code=7)
    call(cli, "signature", "public-key", key, "--output", dest, password=password, code=7)
    call(cli, "signature", "sign", sealed, "--key", key, "--output", dest, password=password, code=7)
    assert dest.read_bytes() == sentinel
    return {"refused_output_commands": 5, "exit_code": 7, "sentinel_unchanged": True}


def exchange(cli, legacy, kit, work, results, snap):
    fixtures = kit / "fixtures"
    sealed, sig, pub = (kit / n for n in ("macos.sealed.aiarc", "macos.sig", "macos.pub"))
    refs = json.loads((kit / "reference-manifest.json").read_bytes())
    check_sig(cli, sealed, sig, pub)
    assert json.loads(protect(cli, "verify", sealed, "--full", "--json"))["verified"] == "full"
    plain = work / "macos-decrypted.aiarc"
    protect(cli, "decrypt", sealed, "--output", plain)
    assert digest(plain) == "045616c3585b8d30618daa6a1e156589a0f2c23fac16fb0631bdf8b0185a6095"
    prior = snap["exchange"](cli, legacy, plain, refs["macos"], work / "mac-archive")
    latest = work / "protected-extracted"
    protect(cli, "extract", sealed, "--output", latest)
    snap["match_tree"](latest, refs["macos"]["gen2"])
    selected = protect(cli, "read", sealed, "--path", "duplicate.bin", "--offset", "64001", "--length", "4000")
    assert selected == (latest / "duplicate.bin").read_bytes()[64001:68001]

    windows = kit / "windows-source.aiarc"
    assert digest(windows) == "1ba52a7770e00c2478f5a30fd4fd878b56c4b1d906159272a777c282c71d6bbf"
    new_key = work / "ephemeral.key"
    key_password = os.urandom(40).hex().encode() + b"\n"
    new_archive, new_sig, new_pub = (work / n for n in ("windows.sealed.aiarc", "windows.sig", "windows.pub"))
    protect(cli, "encrypt", windows, "--output", new_archive)
    call(cli, "signature", "keygen", "--output", new_key, password=key_password)
    call(cli, "signature", "public-key", new_key, "--output", new_pub, password=key_password)
    call(cli, "signature", "sign", new_archive, "--key", new_key, "--output", new_sig, password=key_password)
    check_sig(cli, new_archive, new_sig, new_pub)
    check_sig(cli, new_archive, new_sig, pub, code=3)
    assert json.loads(protect(cli, "verify", new_archive, "--full", "--json"))["verified"] == "full"
    output = work / "windows-decrypted.aiarc"
    protect(cli, "decrypt", new_archive, "--output", output)
    assert output.read_bytes() == windows.read_bytes()
    nc = no_clobber(cli, fixtures / "basic-0.1.aiarc", new_archive, new_key, key_password, work)
    new_key.unlink()
    hashes = {}
    for item in (new_archive, new_sig, new_pub):
        hashes[item.name] = digest(item)
        shutil.copyfile(item, results / item.name)
    return {"macos_to_windows": {"sealed_sha256": digest(sealed), "signature_sha256": digest(sig),
                                 "public_key_sha256": digest(pub), "signed_bytes_verified": True,
                                 "protected_full_and_range": True, "decrypted_snapshot": prior},
            "windows_to_macos": {"public_outputs": hashes, "inner_sha256": digest(windows),
                                 "signed_bytes_verified": True, "decrypted_bytes_match": True},
            "no_clobber": nc}


def main():
    if not __debug__:
        raise RuntimeError("verification requires unoptimized Python")
    kit = Path(__file__).resolve().parent
    results = kit / "results"
    receipt = {"schema_version": 1, "job": "phase5-protection-native-windows", "status": "failed"}
    stage = "manifest"
    try:
        manifest = json.loads((kit / "manifest.json").read_bytes())
        for path, expected in manifest["files"].items():
            if digest(kit / path) != expected:
                raise ValueError("wrong kit member hash")
        stage = "native_environment"
        env = runpy.run_path(str(kit / "phase3_probe.py"))["environment"](kit, False)
        assert env["filesystem"] == "NTFS" and env["drive_type"] == 3
        receipt.update(environment=env, manifest_sha256=digest(kit / "manifest.json"))
        cli, old = kit / "aiarc.exe", kit / "legacy-aiarc.exe"
        receipt["binaries"] = {p.name: digest(p) for p in (cli, old)}
        old_help = call(old, "--help")
        assert b"protect" not in old_help.lower() and b"protect" in call(cli, "--help").lower()
        receipt["legacy_has_no_protect_command"] = True
        snap = runpy.run_path(str(kit / "windows_snapshot_probe.py"))
        with tempfile.TemporaryDirectory(prefix="native-protect-", dir=kit) as folder:
            work = Path(folder)
            stage = "fixed_vectors"
            receipt[stage] = check_fixture(cli, old, kit / "fixtures", work)
            stage = "authenticated_exchange"
            receipt[stage] = exchange(cli, old, kit, work, results, snap)
            stage = "negative_checks"
            receipt[stage] = rejects(cli, kit / "fixtures", kit / "macos.sig", kit / "macos.pub", work)
            stage = "native_filesystem_console"
            fs_report = work / "fs.json"
            child = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", kit / "windows_protection_fs.py",
                                    cli, "--fixtures", kit / "fixtures", "--report", fs_report, "--work-parent", work],
                                   cwd=kit, capture_output=True, timeout=420)
            if fs_report.exists():
                receipt[stage] = json.loads(fs_report.read_bytes())
            if child.returncode or stage not in receipt:
                raise RuntimeError(f"native filesystem/console helper returned {child.returncode}")
        receipt["status"] = "passed"
    except Exception as exc:
        receipt["failed_stage"] = stage
        receipt["error_type"] = type(exc).__name__
        # Commands and passwords are not copied to the return bundle.
        if isinstance(exc, RuntimeError):
            receipt["error"] = str(exc)[:280]
        print(f"Native protection verification failed at {stage} ({type(exc).__name__})")
    finally:
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        with (results / "receipt.json").open("x", encoding="utf-8") as log:
            json.dump(receipt, log, ensure_ascii=False, indent=2)
            log.write("\n")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
