"""Unix-side verification of signed, encrypted histories with a transport-pinned public key.

Requires the dependencies of protection_vector.py. The baseline directory holds the
previously verified native .aiarc files, exchange receipts and reference-manifest.json.
The companion windows_protection_probe.py runs directly on native Windows.
"""
import argparse
import json
from pathlib import Path
import platform
import sys
import tempfile

import exchange
from protection import protect, signature, verify_signature
from protection_vector import ARCHIVE_ROLE, PUBLIC_KEY, Reference

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "windows"))
from check_return import read_regular


def bounded(path, maximum, exact=False):
    data = read_regular(path, maximum)
    if not data or (exact and len(data) != maximum):
        raise ValueError(f"unexpected size: {path.name}")
    return data


def baseline(source, producer):
    history = bounded(source / f"{producer}.aiarc", 2 << 20)
    previous = "macos-self" if producer == "macos" else f"macos-from-{producer}"
    previous = json.loads(bounded(source / (previous + ".json"), 64 << 10))
    refs = bounded(source / "reference-manifest.json", 64 << 10)
    expected = json.loads(refs)[producer]
    if (previous["producer"] != producer or previous["status"] != "passed"
            or exchange.sha256(history) != previous["history_sha256"]
            or {gen: data["originals"] for gen, data in previous["exports"].items()} != expected):
        raise ValueError("source differs from the native exchange baseline")
    return history, previous, exchange.sha256(refs)


def make(args, ref, original, reference_digest, work):
    if {"Darwin": "macos", "Linux": "linux"}.get(platform.system()) != args.producer:
        raise ValueError("the producer must match the native OS")
    plain = work / "source.aiarc"
    plain.write_bytes(original)
    seed = work / "ephemeral.seed"
    sealed = work / (args.producer + ".sealed.aiarc")
    public = work / (args.producer + ".pub")
    signed = work / (args.producer + ".sig")
    signature(args.cli, "keygen", "--output", seed)
    signature(args.cli, "public-key", seed, "--output", public)
    protect(args.cli, "encrypt", plain, "--output", sealed)
    signature(args.cli, "sign", sealed, "--key", seed, "--output", signed)
    verify_signature(args.cli, sealed, public, signed)
    ref.verify(sealed.read_bytes(), public.read_bytes(), signed.read_bytes())
    if ref.open(sealed.read_bytes(), ARCHIVE_ROLE) != original:
        raise ValueError("independent decryption differs from native history")
    args.artifacts.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for path in (sealed, public, signed):
        data = path.read_bytes()
        with (args.artifacts / path.name).open("xb") as output:
            output.write(data)
        hashes[path.name] = exchange.sha256(data)
    exchange.write_json_new(args.artifacts / (args.producer + "-send.json"), {
        "schema_version": 1, "producer": args.producer, "history_sha256": exchange.sha256(original),
        "reference_manifest_sha256": reference_digest, "artifacts_sha256": hashes,
    })


def receive(args, ref, original, previous, reference_digest, work):
    receipt = bounded(args.pins, 256 << 10)
    if exchange.sha256(receipt) != args.pins_sha256:
        raise ValueError("pin document differs from the independently validated transport digest")
    document = json.loads(receipt)
    hashes = document
    for field in args.hash_field.split("."):
        hashes = hashes[field]
    copies = []
    actual = {}
    for suffix, size, exact in ((".sealed.aiarc", 3 << 20, False), (".pub", 32, True), (".sig", 80, True)):
        name = args.producer + suffix
        data = bounded(args.artifacts / name, size, exact)
        actual[name] = exchange.sha256(data)
        if actual[name] != hashes[name]:
            raise ValueError(f"transport digest mismatch: {name}")
        path = work / name
        path.write_bytes(data)
        copies.append(path)
    sealed, public, signed = copies
    verify_signature(args.cli, sealed, public, signed)
    verify_signature(args.cli, sealed, PUBLIC_KEY, signed, code=3)
    ref.verify(sealed.read_bytes(), public.read_bytes(), signed.read_bytes())
    if ref.open(sealed.read_bytes(), ARCHIVE_ROLE) != original:
        raise ValueError("independent decryption differs from native history")
    audit = json.loads(protect(args.cli, "verify", sealed, "--full", "--json").stdout)
    if audit["verified"] != "full":
        raise ValueError("sealed history did not verify fully")
    plain = work / "decrypted.aiarc"
    protect(args.cli, "decrypt", sealed, "--output", plain)
    if bounded(plain, len(original), exact=True) != original:
        raise ValueError("decrypted history differs from native history")
    if (json.loads(protect(args.cli, "list", sealed, "--json").stdout)["entries"]
            != exchange.read_json(args.cli, "list", plain)["entries"]):
        raise ValueError("protected directory listing differs from the original")
    contents = exchange.expected(args.producer, 2)
    sample = protect(args.cli, "read", sealed, "--path", "資料/binary.bin", "--offset", "251", "--length", "31")
    if sample.stdout != contents["資料/binary.bin"][251:282]:
        raise ValueError("protected range read differs from original")
    extracted = work / "selected"
    protect(args.cli, "extract", sealed, "--path", "state.txt", "--output", extracted)
    if (extracted / "state.txt").read_bytes() != contents["state.txt"]:
        raise ValueError("protected selective extraction differs from original")
    result = exchange.verify(args.cli, args.legacy_cli, args.producer, plain, work)
    for field in ("history_sha256", "generations", "exports", "latest_originals"):
        if previous[field] != result[field]:
            raise ValueError(f"decrypted history disagrees with prior verification: {field}")
    result.update(artifacts_sha256=actual, reference_manifest_sha256=reference_digest,
                  pin_document_sha256=args.pins_sha256, public_key_sha256=actual[public.name],
                  independent_crypto_verified=True, wrong_public_key_rejected=True,
                  protected_listing_range_and_extraction_verified=True)
    if "job" in document:
        result["source_job"] = {key: document[key] for key in ("job", "status", "failed_stage")
                                if key in document}
    exchange.write_json_new(args.receipt, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("create", "verify"):
        cmd = commands.add_parser(mode)
        cmd.add_argument("cli", type=Path)
        cmd.add_argument("producer", choices=("macos", "linux") if mode == "create" else ("macos", "linux", "windows"))
        cmd.add_argument("baseline", type=Path)
        cmd.add_argument("artifacts", type=Path)
        cmd.add_argument("--openssl", default="openssl")
        cmd.add_argument("--libsodium")
        if mode == "verify":
            cmd.add_argument("--legacy-cli", type=Path, required=True)
            cmd.add_argument("--pins", type=Path, required=True, help="transport-validated pin document")
            cmd.add_argument("--pins-sha256", required=True, help="trusted SHA-256 of the pin document")
            cmd.add_argument("--hash-field", default="artifacts_sha256", help="dot-separated digest map field")
            cmd.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    args.cli = args.cli.resolve(strict=True)
    original, previous, reference_digest = baseline(args.baseline, args.producer)
    ref = Reference(args.openssl, args.libsodium)
    with tempfile.TemporaryDirectory(prefix="aiarc-sealed-exchange-") as temporary:
        work = Path(temporary).resolve()
        if args.mode == "create":
            make(args, ref, original, reference_digest, work)
        else:
            args.legacy_cli = args.legacy_cli.resolve(strict=True)
            receive(args, ref, original, previous, reference_digest, work)
    print(f"{args.mode} OK: {args.producer} protected history, SHA-256 {exchange.sha256(original)}")


if __name__ == "__main__":
    main()
