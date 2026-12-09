"""Verify the release CLI's dictionary extension and measure two synthetic corpora."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import sys
import tempfile

from blake3 import blake3
import zstandard

from dictionary_vector import FILES, FIXTURE, FOOTER, ROOT, SECTION, build, reference, train
from protection import protect, signature, verify_signature
from snapshot import cli_json, invoke, verified

sys.path.insert(0, str(ROOT))
from experiments.corpus import MTIME  # noqa: E402
from experiments.small_file_corpus import datasets  # noqa: E402


def dictionary_length(archive):
    with archive.open("rb") as stream:
        stream.seek(-FOOTER.size, os.SEEK_END)
        offset, length = FOOTER.unpack(stream.read(FOOTER.size))[4:6]
        stream.seek(offset)
        return next((row[3] for row in SECTION.iter_unpack(stream.read(length)[8:])
                     if row[:2] == (0x400, 1)), 0)


def assert_tree(tree, files):
    actual = {path.relative_to(tree).as_posix(): path.read_bytes()
              for path in tree.rglob("*") if path.is_file()}
    assert actual == files


def ordinary_and_vector(cli, old, work, dictionary, records, passed):
    assert FIXTURE.read_bytes() == build(dictionary, records)
    verified(cli, FIXTURE)
    invoke(old, "list", FIXTURE, code=4)
    info = cli_json(cli, "inspect", FIXTURE)
    assert info["has_zstd_dictionary"] is True and info["zstd_dictionary_chunks"] == 2, info
    assert (info["zstd_chunks"], info["raw_chunks"], info["unique_chunks"]) == (1, 1, 4)
    for path, raw in FILES.items():
        assert invoke(cli, "read", FIXTURE, "--path", path).stdout == raw
        assert invoke(cli, "read", FIXTURE, "--path", path, "--offset", "2",
                      "--length", "3").stdout == raw[2:5]
    extracted = work / "vector"
    invoke(cli, "extract", FIXTURE, "--output", extracted)
    assert_tree(extracted, FILES)
    passed.append("independent 0.1 vector, four files, three codecs, range/full and old CLI exit 4")

    basic = ROOT / "fixtures/basic-0.1.aiarc"
    verified(old, basic)
    verified(cli, basic)
    assert cli_json(cli, "inspect", basic) == cli_json(old, "inspect", basic)
    opaque = work / "opaque.aiarc"
    opaque.write_bytes(build(dictionary, records[2:], required=0, flags=0))
    verified(old, opaque)
    verified(cli, opaque)
    assert cli_json(cli, "inspect", opaque) == cli_json(old, "inspect", opaque)
    passed.append("Basic 0.1 and legacy optional type 0x400 stay readable with identical JSON")


def validation(cli, old, work, dictionary, records, dict_path, passed):
    # Syntactically valid frames with incompatible modes and bounded, invalid
    # dictionary sections test rejection and preservation of existing output.
    path, raw, stored, codec = records[0]
    plain = zstandard.ZstdCompressor(level=3).compress(raw)
    different = bytearray(dictionary)
    different[4] ^= 1
    bad_tables = dictionary[:8] + bytes(len(dictionary) - 8)
    tests = (
        ("flag-without-section", build(None, records), 3, "structure"),
        ("section-without-flag", build(dictionary, records, required=0), 3, "structure"),
        ("unused-dictionary", build(dictionary, records[2:]), 3, "structure"),
        ("oversize-dictionary", build(dictionary + b"x", records), 6, "structure"),
        ("unknown-required-bit", build(dictionary, records, required=3), 4, "structure"),
        ("digest", build(bytes(different), records,
                         dictionary_digest=blake3(dictionary).digest()), 3, "full"),
        ("different-id", build(bytes(different), records), 3, "full"),
        ("invalid-tables", build(bad_tables, records), 3, "full"),
        ("missing-frame-id", build(dictionary, [(path, raw, plain, codec), *records[1:]]), 3, "full"),
        ("trailing-frame", build(dictionary, [(path, raw, stored * 2, codec), *records[1:]]), 3, "full"),
    )
    for name, content, code, verification in tests:
        damaged = work / (name + ".aiarc")
        damaged.write_bytes(content)
        invoke(cli, "verify", damaged, "--" + verification, code=code)
        if verification == "full":
            # No dictionary or compressed DATA is read by structure-only checks.
            invoke(cli, "verify", damaged, "--structure")
            extracted = work / (name + "-restored")
            invoke(cli, "extract", damaged, "--output", extracted, code=code)
            assert not extracted.exists()
    passed.append(f"{len(tests)} malformed headers, sections, dictionaries and frames rejected")

    source = work / "fallback-input"
    source.mkdir()
    payload = random.Random(1234096).randbytes(79)
    (source / "noise").write_bytes(payload)
    plain_output, opt_in_output = work / "fallback-plain.aiarc", work / "fallback-opt-in.aiarc"
    invoke(cli, "pack", source, "--output", plain_output)
    invoke(cli, "pack", source, "--dictionary", dict_path, "--output", opt_in_output)
    assert plain_output.read_bytes() == opt_in_output.read_bytes()
    verified(old, opt_in_output)
    assert invoke(old, "read", opt_in_output, "--path", "noise").stdout == payload
    invoke(cli, "pack", source, "--dictionary", dict_path, "--output", plain_output, code=7)
    assert plain_output.read_bytes() == opt_in_output.read_bytes()
    for name, content, code in (
        ("raw-dict", b"dictionary without a Zstd header", 3),
        ("large-dict", dictionary + b"x", 7),
        ("short-dict", b"1234567", 7),
    ):
        bad = work / name
        bad.write_bytes(content)
        destination = work / (name + ".aiarc")
        invoke(cli, "pack", source, "--dictionary", bad, "--output", destination, code=code)
        assert not destination.exists()
    passed.append("no-gain pack is byte-identical, invalid inputs and existing outputs are preserved")


def compatibility(cli, work, passed):
    history = work / "dict-history.aiarc"
    invoke(cli, "snapshot", "create", FIXTURE, "--output", history, code=4)
    assert not history.exists()
    history.write_bytes((ROOT / "fixtures/snapshot-0.2.aiarc").read_bytes())
    prior = history.read_bytes()
    invoke(cli, "snapshot", "update", history, FIXTURE, code=4)
    assert history.read_bytes() == prior
    passed.append("Snapshot 0.2 rejects dictionary codec on both create and update")

    encrypted = work / "encrypted.aiarc"
    restored = work / "restored.aiarc"
    protect(cli, "encrypt", FIXTURE, "--output", encrypted)
    protect(cli, "verify", encrypted, "--full")
    for path, raw in FILES.items():
        assert protect(cli, "read", encrypted, "--path", path).stdout == raw
    protect(cli, "decrypt", encrypted, "--output", restored)
    assert restored.read_bytes() == FIXTURE.read_bytes()
    key, pubkey, signed = (work / name for name in ("local.key", "local.pub", "local.sig"))
    signature(cli, "keygen", "--output", key)
    signature(cli, "public-key", key, "--output", pubkey)
    signature(cli, "sign", encrypted, "--key", key, "--output", signed)
    verify_signature(cli, encrypted, pubkey, signed)
    passed.append("0.3 encrypted reads, byte-for-byte decrypted archive and detached signature")


def measure(cli, old, work, passed):
    results = {}
    for dataset in datasets():
        corpus = work / dataset.name
        corpus.mkdir()
        for name, raw in dataset.files.items():
            path = corpus / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        for path in corpus.rglob("*"):
            os.chmod(path, 0o755 if path.is_dir() else 0o644)
            os.utime(path, (MTIME, MTIME))
        dictionary = train(dataset.training).as_bytes()
        dict_path = work / (dataset.name + ".zdict")
        dict_path.write_bytes(dictionary)
        profiles = {}
        for label, extra in (("basic", []), ("dictionary", ["--dictionary", dict_path])):
            archive = work / (dataset.name + "-" + label + ".aiarc")
            prior = work / (dataset.name + "-" + label)
            invoke(cli, "pack", corpus, "--output", archive, *extra)
            verified(cli, archive)
            invoke(old, "verify", archive, "--full", code=4 if extra else 0)
            invoke(cli, "extract", archive, "--output", prior)
            assert_tree(prior, dataset.files)
            info = cli_json(cli, "inspect", archive)
            profiles[label] = {
                "archive_bytes": archive.stat().st_size, "data_bytes": info["data_size"],
                "metadata_bytes": info["metadata_size"],
                "dictionary_bytes": dictionary_length(archive),
                "raw_chunks": info["raw_chunks"], "plain_zstd_chunks": info["zstd_chunks"],
                "dictionary_chunks": info.get("zstd_dictionary_chunks", 0),
                "sha256": sha256(archive.read_bytes()).hexdigest(),
            }
        results[dataset.name] = {"files": len(dataset.files),
                                 "logical_bytes": sum(map(len, dataset.files.values())),
                                 **profiles}
        assert profiles["dictionary"]["dictionary_bytes"] == 4096
    passed.append("B01 and MIXED restored byte-for-byte in both ordinary and dictionary profiles")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", required=True, type=Path)
    parser.add_argument("--legacy", required=True, type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    cli, old = args.cli.resolve(), args.legacy.resolve()
    prepared, records = reference()
    dictionary = prepared.as_bytes()
    passed = []
    with tempfile.TemporaryDirectory(prefix="aiarc-dictionary-") as temporary:
        work = Path(temporary).resolve()
        dict_path = work / "fixed.zdict"
        dict_path.write_bytes(dictionary)
        ordinary_and_vector(cli, old, work, dictionary, records, passed)
        validation(cli, old, work, dictionary, records, dict_path, passed)
        compatibility(cli, work, passed)
        results = measure(cli, old, work, passed)
    receipt = {
        "platform": platform.system(), "release": platform.release(), "machine": platform.machine(),
        "cli_sha256": sha256(cli.read_bytes()).hexdigest(),
        "legacy_sha256": sha256(old.read_bytes()).hexdigest(),
        "training_library": f"python-zstandard {zstandard.__version__}",
        "training_zstd": ".".join(map(str, zstandard.ZSTD_VERSION)),
        "passed": passed,
        "measurements": results,
    }
    encoded = json.dumps(receipt, indent=2) + "\n"
    if args.json:
        args.json.write_text(encoded)
    print(encoded, end="")


if __name__ == "__main__":
    main()
