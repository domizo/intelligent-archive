"""Verify bilingual search and MCP source ranges in the specific Mac-built Phase 3 fixture."""
import argparse
import base64
import ctypes
import hashlib
import importlib.util
from ipaddress import IPv4Address
import json
import os
import platform
import socket
import struct
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_SHA256 = "b0f5abd78b215eda7682e768cea8219f71a730915860956df3c04e100fc4a9a4"
# Independent original bytes, including the final LF from the Mac synthetic input.
CASES = {
    "en": ("dog", "fts5_unicode61", "animals.txt", b"A dog is a friendly domestic pet.\n",
           "41e57dc764d6437a9b5a2f0638198e5ff6b4fc421083817c35b307fa0975d965"),
    "ja": ("鉱石の", "fts5_trigram", "ja.md", "星空観測会で鉱石の標本を調べた。\n".encode("utf-8"),
           "96e89123d9641a3fba794ff77224c915448bd5a7c3caea481c9d61b6eb0296ac"),
}


def windows_test_address():
    """Return the IPv4 address selected by the test operator for this run."""
    try:
        address = IPv4Address(os.environ.get("AIARC_WINDOWS_TEST_ADDRESS", ""))
    except ValueError as error:
        raise ValueError("Set AIARC_WINDOWS_TEST_ADDRESS to the test host's IPv4 address") from error
    if address.is_unspecified or address.is_loopback or address.is_multicast or int(address) == 0xFFFF_FFFF:
        raise ValueError("AIARC_WINDOWS_TEST_ADDRESS must identify a host interface")
    return str(address)


def matches_windows_test_address(host):
    return host.get("expected_address") == windows_test_address() and host.get("expected_address_local") is True


def stdio_helpers():
    # Embeddable Python may omit the script directory from its import path.
    here = Path(__file__).resolve()
    helper = here.with_name("stdio.py")
    if not helper.is_file():
        helper = here.parents[2] / "crates/aiarc-mcp/tests/stdio.py"
    spec = importlib.util.spec_from_file_location("aiarc_stdio_checks", helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def environment(archive, rehearsal):
    host = {"system": platform.system(), "machine": platform.machine(),
            "bits": struct.calcsize("P") * 8, "version": platform.version(),
            "python": platform.python_version()}
    if rehearsal:
        return host
    assert host["system"] == "Windows" and host["bits"] == 64, "Windows x64 required"
    expected_address = windows_test_address()
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    process_machine = ctypes.c_ushort()
    native_machine = ctypes.c_ushort()
    query_machine = kernel.IsWow64Process2
    query_machine.argtypes = (wintypes.HANDLE, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort))
    query_machine.restype = wintypes.BOOL
    if not query_machine(wintypes.HANDLE(-1), ctypes.byref(process_machine), ctypes.byref(native_machine)):
        raise ctypes.WinError(ctypes.get_last_error())
    host.update(process_machine=f"0x{process_machine.value:04X}", native_machine=f"0x{native_machine.value:04X}",
                wine=hasattr(ctypes.WinDLL("ntdll"), "wine_get_version"))
    assert process_machine.value == 0 and native_machine.value == 0x8664 and not host["wine"], host

    get_root = kernel.GetVolumePathNameW
    get_root.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    root = ctypes.create_unicode_buffer(32768)
    if not get_root(str(archive), root, len(root)):
        raise ctypes.WinError(ctypes.get_last_error())
    fs = ctypes.create_unicode_buffer(256)
    get_fs = kernel.GetVolumeInformationW
    get_fs.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, wintypes.LPDWORD,
                       wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPWSTR, wintypes.DWORD)
    if not get_fs(root.value, None, 0, None, None, None, fs, len(fs)):
        raise ctypes.WinError(ctypes.get_last_error())
    kernel.GetDriveTypeW.argtypes = (wintypes.LPCWSTR,)
    host.update(filesystem=fs.value, drive_type=kernel.GetDriveTypeW(root.value))
    # A successful local bind verifies the selected NIC address without sending a packet.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((expected_address, 0))
        host.update(expected_address=expected_address, expected_address_local=sock.getsockname()[0] == expected_address)
    assert host["expected_address_local"]
    return host


def check_search(answer, language, mode):
    query, route, path, original, digest = CASES[language]
    assert answer["mode"] == mode and answer["route"] == [route], (query, answer)
    assert answer["index_status"] == answer["vector_status"] == "ready"
    counts = answer["coverage"]
    assert counts["known"] and counts["total_files"] == counts["indexed"] == 2 and counts["vector_rows"] == 1
    assert answer["missing"] == (["semantic_unavailable"] if mode == "semantic" else [])
    hit, = answer["results"]
    assert hit["is_derived"] is True and not hit["truncated"] and hit["segment_id"]
    assert hit["path"] == path and hit["source_digest"] == digest and hit["model"] is None
    assert hit["locator"] == {"type": "byte_range", "start": 0, "end": len(original)}
    assert hit["text"].encode("utf-8") == original and query.encode("utf-8") in original
    return hit


def verify(cli, archive, rehearsal):
    host = environment(archive, rehearsal)
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == ARCHIVE_SHA256
    helper = stdio_helpers()

    def invoke(*args, exit_code=0):
        proc = subprocess.run([cli, *args, "--json"], capture_output=True, timeout=30)
        assert proc.returncode == exit_code, (args, proc.returncode, proc.stderr)
        if exit_code:
            assert not proc.stdout
        result = json.loads((proc.stderr if exit_code else proc.stdout).decode("utf-8"))
        assert result["schema_version"] == 1
        return result

    verified = invoke("verify", archive, "--full")["verified"]
    assert verified == "full"
    models = invoke("models")["models"]
    missing = ("apple-sentence-en" if rehearsal and any(m["id"] == "apple-word-en" and m["available"]
                                                        for m in models) else "apple-word-en")
    assert any(m["id"] == missing and m["available"] is False for m in models)
    if not rehearsal:
        assert not any(m["available"] for m in models), models
    searches = {}
    for lang, (query, *_) in CASES.items():
        searches[lang] = invoke("search", archive, query, "--mode", "fulltext", "--top-k", "1")
        check_search(searches[lang], lang, "fulltext")
    semantic_args = ("search", archive, CASES["en"][0], "--mode", "semantic", "--model", missing, "--top-k", "1")
    denied = invoke(*semantic_args, exit_code=4)
    assert denied["error"]["code"] == 4 and denied["error"]["message"]
    fallback = invoke(*semantic_args, "--allow-fallback")
    check_search(fallback, "en", "semantic")

    with helper.client(cli, [archive], model=missing) as rpc:
        catalog = sorted(t["name"] for t in rpc.request("tools/list", {})["result"]["tools"])
        assert set(catalog) == helper.TOOLS
        allowed, = rpc.call("list_archives", {})["archives"]
        assert allowed["display_name"] == archive.name
        auth = {"archive_id": allowed["archive_id"]}
        info = rpc.call("inspect_archive", auth)
        assert info["requested_model"] == missing and info["embedding_model"] is None
        mcp_search = {}
        for lang, (query, _, path, source, digest) in CASES.items():
            search = rpc.call("search", dict(auth, query=query, mode="fulltext", top_k=1))
            hit = check_search(search, lang, "fulltext")
            start, end = hit["locator"]["start"], hit["locator"]["end"]
            read = rpc.call("read_range", dict(auth, file_id=hit["file_id"], offset=start, length=end-start))
            assert read["encoding"] == "base64" and read["is_derived"] is False
            assert read["verified"] == "referenced_chunks" and read["locator"] == hit["locator"]
            assert read["file"]["path"] == path and read["file"]["source_digest"] == digest
            assert read["byte_length"] == end-start and base64.b64decode(read["data"], validate=True) == source[start:end]
            # Exercise nonzero byte offsets, including the UTF-8 Japanese match.
            needle = query.encode("utf-8")
            offset = source.index(needle)
            partial = rpc.call("read_range", dict(auth, file_id=hit["file_id"], offset=offset, length=len(needle)))
            assert offset > 0 and partial["byte_length"] == len(needle) and partial["is_derived"] is False
            assert partial["locator"] == {"type": "byte_range", "start": offset, "end": offset + len(needle)}
            assert partial["file"]["source_digest"] == digest and partial["verified"] == "referenced_chunks"
            assert base64.b64decode(partial["data"], validate=True) == needle
            mcp_search[lang] = {"query": query, "search": search, "original": read, "partial": partial}
        semantic = dict(auth, query=CASES["en"][0], mode="semantic", top_k=1)
        denied_mcp = rpc.request("tools/call", {"name": "search", "arguments": semantic})
        assert denied_mcp["result"]["isError"] is True
        assert any("unsupported" in b.get("text", "").lower() for b in denied_mcp["result"]["content"])
        fallback_mcp = rpc.call("search", dict(semantic, allow_fallback=True))
        check_search(fallback_mcp, "en", "semantic")
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == ARCHIVE_SHA256
    return {"schema_version": 1, "job": "phase3-windows", "status": "passed", "rehearsal": rehearsal,
            "finished_utc": datetime.now(timezone.utc).isoformat(), "environment": host,
            "manifest_sha256": None if rehearsal else hashlib.sha256(cli.with_name("manifest.json").read_bytes()).hexdigest(),
            "executable_sha256": hashlib.sha256(cli.read_bytes()).hexdigest(), "archive_sha256": ARCHIVE_SHA256,
            "verified": verified, "models": models, "missing_model": missing,
            "queries": {k: v[0] for k, v in CASES.items()},
            "cli": {"fulltext": searches, "strict": {"exit_code": 4, "error": denied}, "fallback": fallback},
            "mcp": {"transport": "stdio", "catalog": catalog, "requested_model": info["requested_model"],
                    "embedding_model": info["embedding_model"], "fulltext": mcp_search,
                    "strict": denied_mcp, "fallback": fallback_mcp}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--rehearsal", action="store_true", help="explicit off-target harness check")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run with Python assertions enabled")
    receipt = verify(args.cli.resolve(strict=True), args.archive.resolve(strict=True), args.rehearsal)
    with args.receipt.open("x", encoding="utf-8") as out:
        out.write(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n")
    print(f"PASS {receipt['job']} ({'rehearsal' if args.rehearsal else 'native x64 Windows'})")
