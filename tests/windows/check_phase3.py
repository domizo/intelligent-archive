"""Verify a native Phase 3 result ZIP against the pinned kit and the Mac originals."""
import argparse
import base64
from datetime import datetime, timedelta
from hashlib import sha256
import io
import json
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import zipfile
import zlib

from check_return import ROOT, read_regular, read_return_files
from phase3_probe import matches_windows_test_address

RUN = ROOT / "target/phase3"
MAC_CLI = ROOT / "target/intelligence/release/aiarc"
MAC_EVIDENCE = ROOT / "docs/internal/evidence/phase3-local-2026-12-08.zip"
MAC_EVIDENCE_SHA256 = "4fa20cb2b860ed9ac7be4ea5b187f729c0fec6d7320b423e849f1e63afb712f5"
ARCHIVE = "mac-english-vector.aiarc"
MODEL = "apple-word-en"
FIXTURE = {
    "en": ("dog", "animals.txt", b"A dog is a friendly domestic pet.\n", "fts5_unicode61"),
    "ja": ("鉱石の", "ja.md", "星空観測会で鉱石の標本を調べた。\n".encode(), "fts5_trigram"),
}
TOOLS = set("list_archives inspect_archive list_files get_metadata get_summary search read_text read_range get_preview".split())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def mac_archive(previous):
    require(sha256(previous).hexdigest() == MAC_EVIDENCE_SHA256, "unexpected original Phase 3 evidence")
    with zipfile.ZipFile(io.BytesIO(previous)) as evidence:
        archive = evidence.read("exchange/" + ARCHIVE)
        expected = json.loads(evidence.read("results/mac-to-linux.json"))["mac_vector_archive_sha256"]
    require(sha256(archive).hexdigest() == expected, "original Mac fixture digest mismatch")
    return archive, expected


def load_inputs(run=RUN):
    kit_bytes = read_regular(run / "windows-kit/phase3-kit.zip", 128 << 20)
    fingerprint = sha256(kit_bytes).hexdigest()
    expected = read_regular(run / "windows-kit.sha256", 256).decode("ascii").split()
    require(expected == [fingerprint, "windows-kit/phase3-kit.zip"], "local kit fingerprint mismatch")
    with zipfile.ZipFile(io.BytesIO(kit_bytes)) as kit:
        manifest_bytes = kit.read("manifest.json")
        manifest = json.loads(manifest_bytes)
        require(manifest["schema_version"] == 1, "unknown local kit manifest")
        archive = kit.read(ARCHIVE)
        executable_hash = sha256(kit.read("aiarc.exe")).hexdigest()
    original, origin_hash = mac_archive(read_regular(MAC_EVIDENCE, 4 << 20))
    require(archive == original, "archive differs from Mac fixture")
    require(manifest["files"][ARCHIVE] == origin_hash and manifest["files"]["aiarc.exe"] == executable_hash,
            "archive or executable differs from the local manifest")
    return archive, {"kit_sha256": fingerprint, "manifest_sha256": sha256(manifest_bytes).hexdigest(),
                     "archive_sha256": origin_hash, "executable_sha256": executable_hash}


def mac_reference(archive_path, cli=MAC_CLI):
    def command(*args):
        return subprocess.check_output([cli, *args], timeout=30)

    require(json.loads(command("verify", archive_path, "--full", "--json"))["verified"] == "full",
            "Mac full verification failed")
    references = {}
    for language, (query, name, original, route) in FIXTURE.items():
        response = json.loads(command("search", archive_path, query, "--mode", "fulltext", "--top-k", "1", "--json"))
        hit, = response["results"]
        require(response["route"] == [route] and hit["path"] == name and hit["is_derived"] is True
                and hit["locator"] == {"type": "byte_range", "start": 0, "end": len(original)}
                and hit["text"].encode() == original and response["coverage"]["vector_rows"] == 1,
                f"unexpected Mac reference for {language}")
        raw = command("read", archive_path, "--path", name, "--offset", "0", "--length", str(len(original)))
        require(raw == original, f"Mac original differs from the fixed input for {language}")
        references[language] = response
    return references


def check_search(observed, ref, mode, missing):
    for key in ("results", "route", "coverage", "index_status", "vector_status"):
        require(observed[key] == ref[key], f"{mode} {key} differs from Mac reference")
    require(observed["mode"] == mode and observed["missing"] == missing, f"unexpected {mode} route or availability")


def check_range(reply, hit, raw, start, end):
    metadata = reply["file"]
    require(reply["encoding"] == "base64" and reply["verified"] == "referenced_chunks"
            and reply["is_derived"] is False and metadata["is_derived"] is False
            and metadata["path"] == hit["path"] and metadata["file_id"] == hit["file_id"]
            and metadata["source_digest"] == hit["source_digest"]
            and reply["locator"] == {"type": "byte_range", "start": start, "end": end}
            and reply["byte_length"] == end - start and base64.b64decode(reply["data"], validate=True) == raw[start:end],
            f"MCP original range [{start},{end}) or metadata differs for {hit['path']}")


def check_receipt(result, pins, references):
    require(result["schema_version"] == 1 and result["job"] == "phase3-windows" and result["status"] == "passed"
            and result["rehearsal"] is False, "a completed native Windows run is required")
    completed = datetime.fromisoformat(result["finished_utc"])
    require(completed.utcoffset() == timedelta(0), "native probe completion time must be UTC")
    env = result["environment"]
    require(env["system"] == "Windows" and env["machine"].upper() == "AMD64" and env["bits"] == 64
            and env["native_machine"] == "0x8664" and env["process_machine"] == "0x0000" and env["wine"] is False
            and env["filesystem"] == "NTFS" and env["drive_type"] == 3
            and matches_windows_test_address(env)
            and re.fullmatch(r"\d+(?:\.\d+){1,3}", env["version"]), "target Windows x64/NTFS evidence mismatch")
    require(all(result[key] == pins[key] for key in ("archive_sha256", "executable_sha256", "manifest_sha256"))
            and result["verified"] == "full", "unverified archive, binary or manifest differs from the local kit")
    require(result["queries"] == {lang: row[0] for lang, row in FIXTURE.items()}, "unexpected bilingual queries")
    models = result["models"]
    require(result["missing_model"] == MODEL and any(m["id"] == MODEL for m in models)
            and all(m["available"] is False for m in models), "Windows model absence was not recorded")
    cli, mcp = result["cli"], result["mcp"]
    require(mcp["transport"] == "stdio" and set(mcp["catalog"]) == TOOLS and len(mcp["catalog"]) == len(TOOLS)
            and mcp["requested_model"] == MODEL and mcp["embedding_model"] is None, "unexpected MCP configuration")
    searches = {}
    for lang, (query, path, raw, route) in FIXTURE.items():
        item = mcp["fulltext"][lang]
        require(item["query"] == query, f"MCP query differs for {lang}")
        check_search(cli["fulltext"][lang], references[lang], "fulltext", [])
        check_search(item["search"], references[lang], "fulltext", [])
        hit, = references[lang]["results"]
        check_range(item["original"], hit, raw, 0, len(raw))
        needle = query.encode()
        start = raw.index(needle)
        check_range(item["partial"], hit, raw, start, start + len(needle))
        searches[lang] = {"query": query, "path": path, "route": route, "byte_range": hit["locator"],
                          "match_byte_range": item["partial"]["locator"], "original_blake3": hit["source_digest"],
                          "original_bytes": len(raw)}
    strict = cli["strict"]
    error = strict["error"]["error"]
    require(strict["exit_code"] == 4 and error["code"] == 4
            and any(reason in error["message"] for reason in ("embedding provider requires macOS", "model is not installed")),
            "CLI strict semantic request was not rejected for the absent model")
    denial = mcp["strict"]["result"]
    require(denial["isError"] is True and any(c.get("type") == "text" and "model unavailable" in c["text"]
            for c in denial["content"]), "MCP strict semantic request was not rejected for the absent model")
    for channel in (cli, mcp):
        check_search(channel["fallback"], references["en"], "semantic", ["semantic_unavailable"])
    return {"job": "phase3-windows", "status": "passed", "finished_utc": result["finished_utc"],
            "environment": env, **pins, "searches": searches,
            "semantic_fallback": {"model": MODEL, "cli_and_mcp_route": ["fts5_unicode61"], "strict_rejected": True}}


def verify_return(payload, pins, references):
    with tempfile.TemporaryDirectory(prefix="phase3-evidence-") as temp:
        snapshot = Path(temp) / "result.zip"
        snapshot.write_bytes(payload)
        data = read_return_files(snapshot, {"receipt.json": 128 << 10, "run.log": 128 << 10})
        result = json.loads(data["receipt.json"].decode("utf-8-sig"))
        lines = data["run.log"].decode("utf-8-sig").splitlines()
        require(lines[:1] == ["Probe exit code: 0"] and "PASS phase3-windows (native x64 Windows)" in lines,
                "Windows launcher log did not record a successful native probe")
        summary = check_receipt(result, pins, references)
    return {**summary, "result_zip_sha256": sha256(payload).hexdigest()}


def verify(result_zip):
    payload = read_regular(result_zip, 2 << 20)
    archive, pins = load_inputs()
    with tempfile.TemporaryDirectory(prefix="phase3-original-") as temp:
        path = Path(temp) / ARCHIVE
        path.write_bytes(archive)
        return verify_return(payload, pins, mac_reference(path))


def verify_evidence(path):
    # The durable bundle has a fixed, flat inventory. Only these bounded members are inflated.
    limits = {n: 128 << 10 for n in ("manifest.json", "mac-search.json", "reference.json", "native-summary.json",
              "phase3_probe.py", "stdio.py", "macos-regression.log", "receipt-checker-negative.json", "SHA256SUMS",
              "animals.txt", "ja.md", "START-PHASE3.cmd", "windows-kit.sha256")}
    limits.update({"windows-results.zip": 2 << 20, MAC_EVIDENCE.name: 4 << 20})
    snapshot = read_regular(path, 4 << 20)
    with zipfile.ZipFile(io.BytesIO(snapshot)) as bundle:
        require(sorted(bundle.namelist()) == sorted(limits), "missing, duplicate or extra evidence member")
    with tempfile.TemporaryDirectory(prefix="phase3-replay-") as temp:
        saved = Path(temp) / "evidence.zip"
        saved.write_bytes(snapshot)
        data = read_return_files(saved, limits)
    lines = [f"{sha256(data[n]).hexdigest()}  {n}" for n in sorted(data) if n != "SHA256SUMS"]
    require(data["SHA256SUMS"].decode("ascii").splitlines() == lines, "stored evidence hash mismatch")
    archive, archive_hash = mac_archive(data[MAC_EVIDENCE.name])
    origin = json.loads(data["reference.json"])
    require(origin["prior_evidence_sha256"] == MAC_EVIDENCE_SHA256 and origin["archive_sha256"] == archive_hash
            and origin["archive_bytes"] == len(archive), "Mac reference identity mismatch")
    manifest = json.loads(data["manifest.json"])
    require(manifest["schema_version"] == 1 and manifest["target"] == "x86_64-pc-windows-gnullvm"
            and manifest["files"][ARCHIVE] == archive_hash, "unexpected kit target or archive hash")
    for name in ("phase3_probe.py", "stdio.py"):
        require(sha256(data[name]).hexdigest() == manifest["files"][name], f"unexpected {name} in archived kit")
    kit_hash, kit_name = data["windows-kit.sha256"].decode("ascii").split()
    require(kit_name == "windows-kit/phase3-kit.zip" and re.fullmatch("[0-9a-f]{64}", kit_hash)
            and data["START-PHASE3.cmd"].count(kit_hash.encode("ascii")) == 1, "launcher kit fingerprint mismatch")
    pins = {"archive_sha256": archive_hash, "kit_sha256": kit_hash, "manifest_sha256": sha256(data["manifest.json"]).hexdigest(),
            "executable_sha256": manifest["files"]["aiarc.exe"]}
    # This immutable two-file fixture stores both original chunks as raw DATA after its 64-byte header.
    refs = json.loads(data["mac-search.json"])
    offset = 64
    for lang, (_, name, original, route) in FIXTURE.items():
        hit, = refs[lang]["results"]
        info = origin["originals"][name]
        require(data[name] == original == archive[offset:offset + len(original)], f"stored original differs for {name}")
        require(info["sha256"] == sha256(original).hexdigest() and info["bytes"] == len(original)
                and info["source_blake3"] == hit["source_digest"] and refs[lang]["route"] == [route]
                and hit["path"] == name and hit["text"].encode() == original and hit["is_derived"] is True
                and hit["locator"] == {"type": "byte_range", "start": 0, "end": len(original)},
                f"archived Mac search differs for {name}")
        offset += len(original)
    summary = verify_return(data["windows-results.zip"], pins, refs)
    require(json.loads(data["native-summary.json"]) == summary, "stored summary differs from replay")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("result_zip", type=Path, nargs="?")
    inputs.add_argument("--evidence", type=Path, help="replay an archived bundle without a local kit or CLI")
    parser.add_argument("--output", type=Path, help="write the verified summary to a new file")
    args = parser.parse_args()
    if platform.system() != "Darwin":
        parser.error("run the return verifier on the Mac containing the original Phase 3 evidence")
    try:
        verified = verify_evidence(args.evidence) if args.evidence else verify(args.result_zip)
        summary = json.dumps(verified, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as output:
                output.write(summary)
    except (KeyError, ValueError, TypeError, OSError, EOFError, zipfile.BadZipFile,
            zlib.error, subprocess.SubprocessError) as error:
        parser.exit(1, f"Phase 3 Windows return verification failed: {error}\n")
    print(summary, end="")


if __name__ == "__main__":
    main()
