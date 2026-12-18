"""Package protected-search fixtures produced and checked on macOS for native Windows."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys
import tempfile
import zipfile

from protected_search import prepare
from protection import protect
from protection_vector import BLOCK_BYTES, HEADER, TAG_BYTES

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from phase3_package import PYTHON_SHA, PYTHON_ZIP, embedded_python, write_kit  # noqa: E402

TARGET = "x86_64-pc-windows-gnullvm"
RUN = ROOT / "target/phase5-protected-search-native"
BUILDS = ROOT / "target/phase5-closeout"
EVIDENCE = ROOT / "docs/internal/evidence/phase5-closeout-2026-12-09.zip"
EVIDENCE_SHA = "10818e90a85dc8b85585a11ec0d71506d7fd8f8940d79ab36793be8b7d2426cf"
KIT_NAME = "protected-search"
PROBE = "windows_protected_search_probe.py"


def verify_binaries(mac_cli, windows_cli):
    assert sha256(EVIDENCE.read_bytes()).hexdigest() == EVIDENCE_SHA
    with zipfile.ZipFile(EVIDENCE) as evidence:
        report = json.loads(evidence.read("phase5-closeout.json"))
    assert report["windows"]["target"] == TARGET
    assert report["windows"]["cross_build_exit_code"] == 0
    mac_hash = sha256(mac_cli.read_bytes()).hexdigest()
    assert mac_hash == report["cli_sha256"], "unexpected macOS CLI build"
    assert sha256(windows_cli).hexdigest() == report["windows"]["cli_sha256"], "unexpected Windows CLI build"
    return mac_hash


def build_reference(cli, work):
    sealed = work / "macos.sealed.aiarc"
    damaged = work / "macos.damaged-index.aiarc"
    original, queries, expected, block, index_bytes = prepare(cli, work / "setup", sealed, damaged)
    encoded = sealed.read_bytes()
    changed = damaged.read_bytes()
    tag_offset = HEADER.size + block * (BLOCK_BYTES + TAG_BYTES) + BLOCK_BYTES
    assert len(encoded) == len(changed)
    assert encoded[:tag_offset] == changed[:tag_offset] and encoded[tag_offset] ^ changed[tag_offset] == 1
    assert encoded[tag_offset + 1:] == changed[tag_offset + 1:]
    assert json.loads(protect(cli, "verify", sealed, "--full", "--json").stdout)["verified"] == "full"

    reference = {}
    languages = {"fts5_unicode61": "english", "fts5_trigram": "japanese"}
    for (query, mode, options, path, route), expected_response in zip(queries, expected, strict=True):
        if mode != "fulltext":
            continue
        response = json.loads(protect(cli, "search", sealed, query, "--mode", mode, *options, "--json").stdout)
        assert response == expected_response and response["route"] == [route]
        hit = response["results"][0]
        assert hit["path"] == path
        locator = hit["locator"]
        start, end = locator["start"], locator["end"]
        source = original[path]
        whole = protect(cli, "read", sealed, "--path", path).stdout
        part = protect(cli, "read", sealed, "--path", path, "--offset", str(start),
                       "--length", str(end - start)).stdout
        assert whole == source and part == source[start:end] == hit["text"].encode("utf-8")
        reference[languages[route]] = {"query": query, "expected": response, "original_bytes": len(source),
                                       "original_sha256": sha256(source).hexdigest(),
                                       "locator_sha256": sha256(part).hexdigest()}
    assert set(reference) == set(languages.values())
    metadata = json.loads(protect(cli, "search", sealed, "galaxy", "--mode", "metadata", "--json").stdout)
    assert metadata == json.loads(protect(cli, "search", damaged, "galaxy", "--mode", "metadata", "--json").stdout)
    for archive, options, password in (
        (sealed, ("--mode", "fulltext"), b"wrong synthetic passphrase\n"),
        (damaged, ("--mode", "fulltext"), None),
        (damaged, ("--mode", "fulltext", "--allow-fallback"), None),
        (damaged, (), None),
    ):
        override = {"password": password} if password is not None else {}
        failed = protect(cli, "search", archive, "galaxy", "--json", *options, code=3, **override)
        assert not failed.stdout and b"encrypted block authentication failed" in failed.stderr
    assert sealed.read_bytes() == encoded and damaged.read_bytes() == changed
    receipt = {"schema_version": 1, "index_bytes": index_bytes, "tampered_block": block,
               "tampered_tag_offset": tag_offset, "queries": reference, "metadata": metadata}
    return {sealed.name: encoded, damaged.name: changed,
            "macos-reference.json": (json.dumps(receipt, indent=2, ensure_ascii=False) + "\n").encode("utf-8")}


def main():
    if not __debug__ or sys.platform != "darwin":
        raise RuntimeError("package on macOS with Python assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=RUN)
    parser.add_argument("--mac-cli", type=Path, default=BUILDS / "aiarc-all-features")
    parser.add_argument("--windows-cli", type=Path, default=BUILDS / "aiarc-windows-x64.exe")
    parser.add_argument("--python-zip", type=Path, default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    args = parser.parse_args()
    run = args.run.resolve()
    kit = run / "windows-kit" / f"{KIT_NAME}-kit.zip"
    if kit.exists():
        raise FileExistsError(f"preserve the existing kit and choose another --run: {kit}")
    mac_cli = args.mac_cli.resolve(strict=True)
    windows_cli = args.windows_cli.read_bytes()
    mac_hash = verify_binaries(mac_cli, windows_cli)
    payload = embedded_python(args.python_zip)
    payload.update({"aiarc.exe": windows_cli, PROBE: Path(__file__).with_name(PROBE).read_bytes(),
                    "phase3_probe.py": (ROOT / "tests/windows/phase3_probe.py").read_bytes()})
    with tempfile.TemporaryDirectory(prefix="aiarc-ntfs-protected-search-") as temporary:
        payload.update(build_reference(mac_cli, Path(temporary).resolve()))
    manifest = {"schema_version": 1, "target": TARGET, "macos_cli_sha256": mac_hash,
                "macos_platform": platform.platform(), "reference_evidence_sha256": EVIDENCE_SHA,
                "python_distribution_sha256": PYTHON_SHA}
    write_kit(run, payload, manifest, KIT_NAME, PROBE)


if __name__ == "__main__":
    main()
