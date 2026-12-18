"""Verify an installed Python wheel against synthetic originals and the local release CLI."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from importlib.machinery import EXTENSION_SUFFIXES
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile

import intelligent_archive as ia


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = runpy.run_path(str(Path(__file__).with_name("range.py")))
MIB = 1024 * 1024


def rejects(error, call, *args, **kwargs):
    try:
        call(*args, **kwargs)
    except error:
        return
    raise AssertionError(f"{call.__name__} should raise {error.__name__}")


def check(cli, root, model_fixture=None):
    def local(*args):
        proc = FIXTURE["command"](cli, *args)
        proc.check_returncode()
        return proc.stdout

    # No source checkout or CLI in this subprocess's import/executable search path.
    empty = root / "empty"
    empty.mkdir()
    env = {**os.environ, "PATH": str(empty)}
    standalone = subprocess.run(
        [sys.executable, "-I", "-c",
         "import intelligent_archive as ia, json, sysconfig; from pathlib import Path; "
         "import sys, shutil; from importlib.machinery import EXTENSION_SUFFIXES; "
         "assert shutil.which('aiarc') is None; location=Path(sysconfig.get_path('platlib')).resolve(); "
         "assert Path(ia.__file__).resolve().is_relative_to(location); "
         "assert any(Path(m.__file__).resolve().is_relative_to(location) and m.__file__.endswith(tuple(EXTENSION_SUFFIXES)) "
         "for n,m in sys.modules.items() if n.split('.')[0]=='intelligent_archive' and getattr(m,'__file__',None)); "
         "a=ia.open(sys.argv[1]); print(json.dumps(a.read('docs/a.txt').decode())); a.close()",
         str(ROOT / "fixtures/basic-0.1.aiarc")],
        cwd=empty, env=env, capture_output=True, text=True, timeout=30,
    )
    if standalone.returncode:
        raise RuntimeError(standalone.stderr)
    assert json.loads(standalone.stdout) == "hello\n"

    passed = ["isolated installed import and read"]
    for name in ("basic-0.1.aiarc", "preview-1.aiarc", "intelligence-1.aiarc"):
        original = ROOT / "fixtures" / name
        with ia.open(str(original)) as archive:
            assert archive.list() == json.loads(local("list", original, "--json"))
            assert archive.read("docs/a.txt") == b"hello\n"
            assert archive.verify(full=True) is None
        passed.append(f"fixed fixture {name}")

    indexed = FIXTURE["fixture"](cli, root)
    japanese = FIXTURE["JA"]
    offset = japanese.index("鉱石の".encode())
    with ia.open(indexed) as archive:
        assert isinstance(archive, ia.Archive)
        first = archive.list(prefix="docs", limit=2)
        assert first == json.loads(local("list", indexed, "--prefix", "docs", "--limit", "2", "--json"))
        assert first["next_cursor"]
        assert archive.list(prefix="docs", limit=2, after=first["next_cursor"]) == json.loads(
            local("list", indexed, "--prefix", "docs", "--limit", "2", "--after", first["next_cursor"], "--json"))
        passed.append("paginated list and cursor")
        assert archive.verify() is None and archive.verify(full=True) is None
        passed.append("structure and full verification")
        assert type(archive.read("docs/ja.md")) is bytes
        assert archive.read("docs/ja.md") == local("read", indexed, "--path", "docs/ja.md") == japanese
        assert archive.read_range("docs/ja.md", offset, 9) == "鉱石の".encode()
        assert archive.read_range("docs/ja.md", len(japanese), 0) == b""
        with (root / "src/ballast.bin").open("rb") as f:
            f.seek(12345)
            expected = f.read(393216)
        assert archive.read_range("ballast.bin", 12345, len(expected)) == expected
        passed.append("binary and UTF-8 ranges including EOF and chunk boundaries")

        routes = {}
        for query, path in [("telescope", "docs/en.txt"), ("鉱石の", "docs/ja.md")]:
            result = archive.search(query, mode="fulltext", prefix="docs", top_k=1)
            assert result == json.loads(local("search", indexed, query, "--mode", "fulltext", "--prefix", "docs",
                                              "--top-k", "1", "--json"))
            hit, = result["results"]
            start, end = hit["locator"]["start"], hit["locator"]["end"]
            assert hit["is_derived"] and hit["path"] == path
            assert archive.read_range(path, start, end - start) == hit["text"].encode()
            routes[query] = result["route"]
            passed.append(f"FTS and original locator {query}")
        assert archive.search("docs/ja.md", mode="metadata") == json.loads(
            local("search", indexed, "docs/ja.md", "--mode", "metadata", "--json"))
        passed.append("metadata-only search")
        rejects(NotImplementedError, archive.search, "telescope", mode="semantic")
        fallback = archive.search("telescope", mode="semantic", allow_fallback=True)
        assert fallback == json.loads(local("search", indexed, "telescope", "--mode", "semantic",
                                            "--allow-fallback", "--json"))
        assert fallback["route"] == ["fts5_unicode61"] and "semantic_unavailable" in fallback["missing"]
        passed.append("no-model strict rejection and opt-in fallback")
        rejects(ValueError, archive.read, "docs")
        rejects(FileNotFoundError, archive.read, "absent.txt")
        rejects(ValueError, archive.read_range, "docs/ja.md", len(japanese), 1)
        rejects(OverflowError, archive.read_range, "docs/ja.md", -1, 1)
        rejects(OverflowError, archive.read_range, "docs/ja.md", 2**64, 1)
        rejects(ValueError, archive.list, limit=0)
        rejects(ValueError, archive.search, "telescope", top_k=0)
        passed.append("invalid ranges, missing entries, limits and argument errors")
        with ThreadPoolExecutor(max_workers=2) as workers:
            calls = [workers.submit(archive.search, "鉱石の", mode="fulltext"),
                     workers.submit(archive.read, "docs/ja.md")]
            assert calls[0].result(timeout=30)["results"][0]["path"] == "docs/ja.md"
            assert calls[1].result(timeout=30) == japanese
        passed.append("shared handle across Python threads")

    archive.close()
    rejects(ValueError, archive.list)
    rejects(ValueError, archive.search, "telescope")
    rejects(FileNotFoundError, ia.open, root / "absent.aiarc")
    passed.append("context close, repeated close and missing archive")

    if model_fixture is None:
        model_fixture = root / "mac-vector.aiarc"
        with zipfile.ZipFile(ROOT / "docs/internal/evidence/phase3-local-2026-12-08.zip") as z:
            model_fixture.write_bytes(z.read("exchange/mac-english-vector.aiarc"))
    models = json.loads(local("models", "--json"))["models"]
    with ia.open(model_fixture) as vectors:
        if any(m["id"] == "apple-word-en" and m["available"] for m in models):
            answer = vectors.search("puppy", mode="semantic", model="apple-word-en")
            assert answer == json.loads(local("search", model_fixture, "puppy", "--mode", "semantic",
                                              "--model", "apple-word-en", "--json"))
            assert answer["results"][0]["path"] == "animals.txt" and answer["route"] == ["semantic_exact"]
            passed.append("installed local embedding model and vector results")
        absent = next((m["id"] for m in models if not m["available"]), None)
        if absent is not None:
            rejects(NotImplementedError, vectors.search, "dog", mode="semantic", model=absent)
            answer = vectors.search("dog", mode="semantic", model=absent, allow_fallback=True)
            assert answer == json.loads(local("search", model_fixture, "dog", "--mode", "semantic",
                                              "--model", absent, "--allow-fallback", "--json"))
            assert answer["route"] == ["fts5_unicode61"] and answer["results"][0]["path"] == "animals.txt"
            passed.append("unavailable named local model and explicit fallback")

    basic = root / "basic.aiarc"
    corrupt = root / "corrupt.aiarc"
    shutil.copyfile(basic, corrupt)
    data_offset = FIXTURE["sections"](corrupt.read_bytes())[1][0]
    with corrupt.open("r+b") as f:
        f.seek(data_offset)
        first_byte = f.read(1)[0]
        f.seek(data_offset)
        f.write(bytes([first_byte ^ 1]))
    with ia.open(corrupt) as suspect:
        assert suspect.verify() is None
        rejects(ValueError, suspect.verify, full=True)
    passed.append("full verification detects damaged DATA")

    mutable = root / "mutable.aiarc"
    shutil.copyfile(indexed, mutable)
    with ia.open(mutable) as pinned:
        assert pinned.search("鉱石の", mode="fulltext")["results"]
        with mutable.open("ab") as changed:
            changed.write(b"x")
        rejects(ValueError, pinned.list)
        rejects(ValueError, pinned.search, "鉱石の", mode="fulltext")
        rejects(ValueError, pinned.read, "docs/ja.md")
    passed.append("mutated open file rejected for metadata, cached index and DATA")

    large = root / "large"
    large.mkdir()
    (large / "empty.bin").touch()
    with (large / "large.bin").open("wb") as f:
        f.seek(16 * MIB)
        f.write(b"!")
    large_archive = root / "large.aiarc"
    local("pack", large, "--output", large_archive)
    with ia.open(large_archive) as limited:
        assert limited.read("empty.bin") == limited.read_range("empty.bin", 0, 0) == b""
        rejects(ValueError, limited.read, "large.bin")
        rejects(ValueError, limited.read_range, "large.bin", 0, 16 * MIB + 1)
        assert limited.read_range("large.bin", 16 * MIB - 1, 2) == b"\x00!"
        boundary = limited.read_range("large.bin", 1, 16 * MIB)
        assert len(boundary) == 16 * MIB and boundary[-1:] == b"!" and boundary.count(0) == len(boundary) - 1
    passed.append("bounded whole-file reads and slices above 16 MiB file offset")

    timings = {}
    for label in ("reuse_open_handle", "open_search_close"):
        elapsed = []
        with ia.open(indexed) as reused:
            reused.search("鉱石の", mode="fulltext")
            for _ in range(7):
                start = time.perf_counter_ns()
                if label == "reuse_open_handle":
                    result = reused.search("鉱石の", mode="fulltext")
                else:
                    with ia.open(indexed) as fresh:
                        result = fresh.search("鉱石の", mode="fulltext")
                elapsed.append(time.perf_counter_ns() - start)
                assert result["results"][0]["path"] == "docs/ja.md"
        timings[label] = {"trials": len(elapsed), "median_us": round(statistics.median(elapsed) / 1000, 2)}
    installed = distribution("intelligent-archive")
    native, = [installed.locate_file(f) for f in installed.files if str(f).endswith(tuple(EXTENSION_SUFFIXES))]
    return {"platform": platform.platform(), "python": platform.python_version(), "passed": passed,
            "sdk_version": installed.version, "installed_extension_sha256": hashlib.sha256(native.read_bytes()).hexdigest(),
            "cli_sha256": hashlib.sha256(cli.read_bytes()).hexdigest(),
            "archive_sha256": hashlib.sha256(indexed.read_bytes()).hexdigest(), "archive_bytes": indexed.stat().st_size,
            "routes": routes, "process_local_search_timings": timings}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="aiarc-python-test-") as work:
        report = check(args.cli.resolve(), Path(work).resolve())
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            out.write(encoded)
    print(encoded, end="")
