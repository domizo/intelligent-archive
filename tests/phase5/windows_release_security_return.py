"""Check the fixed-NTFS security retest receipt and replay search results on macOS."""

import argparse
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from protection import protect
from windows_delta_sync_return import matches_windows_test_address, read_member, read_regular
from windows_protected_search_return import HASH, PYTHON_MEMBER, QUERIES, ROOT, TARGET, digest


JOB = "windows-release-security-native"
SEALED = "macos.sealed.aiarc"
REFERENCE = "macos-reference.json"
FIXTURES = (SEALED, REFERENCE)
KIT_LIMITS = {SEALED: 4 << 20, REFERENCE: 192 << 10, "aiarc.exe": 16 << 20,
              "phase3_probe.py": 128 << 10, "windows_release_security_probe.py": 128 << 10}
REVIEW_EVIDENCE = "release-security-review-2026-12-09.zip"
REVIEW_SHA256 = "06fa3d7dcb57b41e76def0e13bd0e0169d998f53310843a75d474f4f95728ff0"
FIXTURE_EVIDENCE = "phase5-protected-search-native-2026-12-09.zip"
FIXTURE_SHA256 = "0905fb1eed6f7c9c6a3253e0be47bcc38d8f3db535d9e36871b0b5fa9e72d5a0"
PYTHON_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"
CHECKS = ["baseline-access", "active-sharing", "concurrent-search", "handle-release",
          "preflight-query-limit", "preflight-filter-policy", "read-only-artifacts"]
SHARING = {"baseline": {"read": 0, "write": 0, "delete": 0},
           "active": {"read": 0, "write": 32, "delete": 32},
           "released": {"read": 0, "write": 0, "delete": 0},
           "preexisting": {"write": 5, "delete": 5},
           "concurrent_match": True, "holder_match": True}
INVALID_REQUESTS = {
    "query-limit": ("q" * 257, (), 6, "resource limit: query bytes or top_k"),
    "filter-policy": ("galaxy", ("--min-size", "2", "--max-size", "1"),
                      7, "safety policy: invalid search filter"),
}


def unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"duplicate JSON key: {name!r}")
        result[name] = value
    return result


def load_json(data):
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_object)


def read_evidence(name, expected_hash, limit, entries):
    raw = read_regular(ROOT / "docs/internal/evidence" / name, limit)
    assert digest(raw) == expected_hash, name
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        return {path: read_member(bundle, bundle.getinfo(path), maximum)
                for path, maximum in entries.items()}


def returned_files(raw):
    limits = {"results/receipt.json": 128 << 10, "results/run.log": 128 << 10}
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        names = [entry.orig_filename.replace("\\", "/") for entry in entries]
        if len(names) != len(limits) or set(names) != limits.keys():
            raise ValueError("unexpected paths or duplicate files in native return ZIP")
        return {name.removeprefix("results/"): read_member(bundle, entry, limits[name])
                for name, entry in zip(names, entries, strict=True)}


def kit_files(raw, review, fixtures):
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        names = {entry.orig_filename.casefold() for entry in entries}
        if len(entries) > 64 or len(names) != len(entries) or sum(e.file_size for e in entries) > 64 << 20:
            raise ValueError("unexpected kit inventory or uncompressed size")
        manifest = read_member(bundle, bundle.getinfo("manifest.json"), 128 << 10)
        meta = load_json(manifest)
        assert (meta["schema_version"], meta["target"]) == (1, TARGET)
        assert meta["review_evidence_sha256"] == REVIEW_SHA256
        assert meta["fixture_evidence_sha256"] == FIXTURE_SHA256
        assert meta["python_distribution_sha256"] == PYTHON_SHA256
        hashes = meta["files"]
        assert {entry.orig_filename for entry in entries} == {"manifest.json", *hashes}
        assert KIT_LIMITS.keys() <= hashes.keys() and "python/python.exe" in hashes
        assert all(HASH.fullmatch(value) for value in hashes.values())
        assert meta["windows_cli_sha256"] == hashes["aiarc.exe"] == review["windows"]["binary_sha256"]
        for name, data in fixtures.items():
            assert hashes[name] == digest(data), f"wrong Mac fixture: {name}"
        for entry in entries:
            name = entry.orig_filename
            if name == "manifest.json":
                continue
            limit = KIT_LIMITS.get(name)
            if limit is None:
                if not PYTHON_MEMBER.fullmatch(name):
                    raise ValueError(f"unexpected kit path: {name!r}")
                limit = 16 << 20
            assert digest(read_member(bundle, entry, limit)) == hashes[name], f"kit SHA-256 differs: {name}"
        return manifest, meta


def verify_receipt(files, manifest, meta):
    receipt = load_json(files["receipt.json"])
    log = files["run.log"].decode("utf-8-sig").splitlines()
    if receipt.get("status") != "passed" or log[:1] != ["Probe exit code: 0"]:
        raise ValueError((log[:1], receipt.get("status"), receipt.get("failed_stage"), receipt.get("checks")))
    assert (receipt["schema_version"], receipt["job"]) == (1, JOB)
    assert receipt["manifest_sha256"] == digest(manifest)
    assert receipt["binaries"] == {"aiarc.exe": meta["files"]["aiarc.exe"]}
    assert receipt["fixtures"] == {name: meta["files"][name] for name in FIXTURES}
    env = receipt["environment"]
    assert (env["system"], env["machine"].upper(), env["bits"], env["process_machine"],
            env["native_machine"]) == ("Windows", "AMD64", 64, "0x0000", "0x8664")
    assert env["wine"] is False and (env["filesystem"], env["drive_type"]) == ("NTFS", 3)
    assert matches_windows_test_address(env)
    assert datetime.fromisoformat(receipt["finished_utc"]).utcoffset() == timedelta(), "timestamp must be UTC"
    assert receipt["checks"] == CHECKS and receipt["inputs_unchanged"] is True
    sharing = receipt["sharing"]
    assert sharing == SHARING and sharing["concurrent_match"] is True and sharing["holder_match"] is True
    assert all(type(code) is int for stage in ("baseline", "active", "released", "preexisting")
               for code in sharing[stage].values())
    assert receipt["preflight"].keys() == INVALID_REQUESTS.keys()
    for name, (_, _, code, message) in INVALID_REQUESTS.items():
        diagnostic = {"schema_version": 1, "error": {"code": code, "message": message}}
        result = receipt["preflight"][name]
        assert result == {"exit_code": code, "stdout_bytes": 0, "stdin_open": True, "diagnostic": diagnostic}, name
        assert type(result["stdout_bytes"]) is int and result["stdin_open"] is True
    return receipt


def invalid_with_open_stdin(cli, sealed, query, options, exit_code):
    arguments = [cli, "protect", "search", sealed, query, "--mode", "fulltext", "--json",
                 *options, "--passphrase-stdin"]
    with subprocess.Popen(arguments, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            # Waiting before closing or writing stdin distinguishes an early rejection
            # from one that only occurs after a failed passphrase read.
            code = child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            raise
        stdout, stderr = child.communicate(timeout=2)
    assert code == exit_code and not stdout
    return load_json(stderr)


def replay(cli, work, fixtures, receipt):
    sealed = work / SEALED
    sealed.write_bytes(fixtures[SEALED])
    reference = load_json(fixtures[REFERENCE])
    assert reference["schema_version"] == 1 and reference["queries"].keys() == QUERIES.keys()
    assert receipt["queries"].keys() == QUERIES.keys()
    for language, (query, route, path) in QUERIES.items():
        expected = reference["queries"][language]
        mac = load_json(protect(cli, "search", sealed, query, "--mode", "fulltext", "--json").stdout)
        assert expected["query"] == query and mac == expected["expected"] == receipt["queries"][language]
        assert mac["mode"] == "fulltext" and mac["route"] == [route] and mac["index_status"] == "ready"
        hit, = mac["results"]
        assert hit["path"] == path and hit["is_derived"] is True
        locator = hit["locator"]
        start, end = locator["start"], locator["end"]
        assert locator["type"] == "byte_range" and type(start) is type(end) is int
        assert 0 <= start < end <= expected["original_bytes"]
        part = protect(cli, "read", sealed, "--path", path, "--offset", str(start),
                       "--length", str(end - start)).stdout
        assert digest(part) == expected["locator_sha256"] and part == hit["text"].encode("utf-8")
    for name, (query, options, code, _) in INVALID_REQUESTS.items():
        assert invalid_with_open_stdin(cli, sealed, query, options, code) == receipt["preflight"][name]["diagnostic"]
    assert read_regular(sealed, KIT_LIMITS[SEALED]) == fixtures[SEALED]
    return {"matches_macos_search": len(QUERIES), "locators_match_original_bytes": len(QUERIES),
            "invalid_requests_rejected_while_stdin_open": len(INVALID_REQUESTS)}


def check(returned, kit, cli):
    if not __debug__ or sys.platform != "darwin":
        raise RuntimeError("run on macOS with Python assertions enabled")
    raw = read_regular(returned, 2 << 20)
    media = read_regular(kit, 32 << 20)
    files = returned_files(raw)
    reviewed = read_evidence(REVIEW_EVIDENCE, REVIEW_SHA256, 2 << 20, {"review.json": 192 << 10})
    review = load_json(reviewed["review.json"])
    original = read_evidence(FIXTURE_EVIDENCE, FIXTURE_SHA256, 8 << 20,
                             {f"inputs/{name}": KIT_LIMITS[name] for name in FIXTURES})
    fixtures = {path.removeprefix("inputs/"): data for path, data in original.items()}
    manifest, meta = kit_files(media, review, fixtures)
    receipt = verify_receipt(files, manifest, meta)
    mac_sha = digest(read_regular(cli, 64 << 20))
    assert mac_sha == review["protection"]["cli_sha256"], "macOS CLI differs from the reviewed build"
    with tempfile.TemporaryDirectory(prefix="aiarc-ntfs-review-return-") as temp:
        replayed = replay(cli, Path(temp).resolve(), fixtures, receipt)
    return {"schema_version": 1, "status": "validated", "return_sha256": digest(raw),
            "kit_sha256": digest(media), "macos_cli_sha256": mac_sha,
            "windows_receipt_sha256": digest(files["receipt.json"]),
            "artifacts_sha256": {name: digest(data) for name, data in files.items()},
            "windows_native_receipt": receipt, "macos_reference_replay": replayed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("returned", type=Path)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--mac-cli", type=Path, default=ROOT / "target/release-security-review/aiarc-all-features")
    parser.add_argument("--json", type=Path, help="write verified results at a new path")
    args = parser.parse_args()
    result = check(args.returned, args.kit, args.mac_cli.resolve(strict=True))
    content = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(content)
    print(content, end="")


if __name__ == "__main__":
    main()
