"""Exercise the release CLI against a loopback origin and independently measure archive reads."""
import argparse
from datetime import datetime, timezone
from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import random
import re
import statistics
import struct
import subprocess
import tempfile
import threading
import time

MIB = 1024 * 1024
EN = b"A telescope follows the stars.\n"
JA = "天体望遠鏡で鉱石の標本を観察した。\n".encode()
TAG = '"fixture-v1"'
QUERY_MARKER = "local-fixture-signature"


def sections(raw):
    """Read the section offsets from the known-good, locally generated fixture."""
    offset, size = struct.unpack_from("<QQ", raw, len(raw) - 96 + 16)
    assert offset + size == len(raw) - 96
    records = raw[offset + 8:offset + size]
    return {kind: (begin, begin + length) for kind, _, begin, length, _, _
            in struct.iter_unpack("<IIQQ32s8s", records)}


def overlap(left, right):
    return max(0, min(left[1], right[1]) - max(left[0], right[0]))


class Handler(BaseHTTPRequestHandler):
    # A new TCP connection per request deliberately avoids a local keep-alive speed advantage.
    protocol_version = "HTTP/1.0"

    def log_message(self, *_):
        pass

    def do_HEAD(self):
        self.serve()

    def do_GET(self):
        self.serve()

    def serve(self):
        origin = self.server
        with origin.lock:
            scenario = origin.scenario
            n = len(origin.events)
            event = {"method": self.command, "range": self.headers.get("Range"),
                     "if_match": self.headers.get("If-Match"),
                     "accept_encoding": self.headers.get("Accept-Encoding")}
            origin.events.append(event)
            consumed_target = origin.consumed_target
            if scenario == "after_payload" and event["range"] == origin.target_range:
                origin.consumed_target = True
        raw = origin.raw
        match = re.fullmatch(r"bytes=(\d+)-(\d+)", event["range"] or "")
        response = 200
        body = b""
        headers = {"ETag": TAG, "Accept-Ranges": "bytes"}
        if self.path.split("?")[0] != "/fixture.aiarc":
            response = 404
        elif self.command == "HEAD":
            response = 405 if scenario == "no_head" else 200
        elif scenario == "ignored_range":
            body = raw
        elif match and 0 <= int(match[1]) <= int(match[2]) < len(raw):
            start, last = int(match[1]), int(match[2])
            response = 206
            body = raw[start:last + 1]
            count = len(raw)
            if scenario == "changed_length" and n >= 2:
                count += 1
            if scenario == "wrong_range" and n >= 2:
                last += 1
            headers["Content-Range"] = f"bytes {start}-{last}/{count}"
            if (scenario == "changed_tag" and n >= 2) or (scenario == "after_payload" and consumed_target):
                headers["ETag"] = '"fixture-v2"'
            if scenario == "changed_encoding" and n >= 2:
                headers["Content-Encoding"] = "gzip"
            if scenario == "precondition_failed" and n >= 2:
                response, body = 412, b""
            if scenario == "truncated" and n >= 2:
                headers["Content-Length"] = str(len(body))
                body = body[:-1]
            if scenario == "unavailable_once" and n == 1:
                response, body = 503, b""
        elif not match:
            body = raw
        else:
            response = 416
        if scenario == "weak_tag":
            headers["ETag"] = "W/" + TAG
        if scenario == "long_tag":
            headers["ETag"] = '"' + "f" * 1024 + '"'
        if scenario == "missing_tag":
            del headers["ETag"]
        if scenario == "redirect":
            response, body = 302, b""
            headers["Location"] = "/elsewhere"
        headers.setdefault("Content-Length", str(len(raw) if self.command == "HEAD" and response == 200 else len(body)))
        event["status"] = response
        if response == 206:
            event["served"] = [start, start + len(body)]
        self.send_response(response)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command == "GET":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass  # The CLI can reject an unexpected response before consuming its body.


@contextmanager
def local_origin(raw):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as origin:
        origin.raw = raw
        origin.lock = threading.Lock()
        origin.events = []
        origin.scenario = "normal"
        origin.target_range = None
        origin.consumed_target = False
        worker = threading.Thread(target=origin.serve_forever, daemon=True)
        worker.start()
        try:
            yield origin
        finally:
            origin.shutdown()
            worker.join()


def command(cli, *args):
    return subprocess.run([cli, *args], capture_output=True, timeout=45)


def fixture(cli, root):
    src = root / "src"
    docs = src / "docs"
    docs.mkdir(parents=True)
    (src / "ballast.bin").write_bytes(random.Random(44001).randbytes(8 * MIB))
    (docs / "en.txt").write_bytes(EN)
    (docs / "ja.md").write_bytes(JA)
    for path in (src / "ballast.bin", docs / "en.txt", docs / "ja.md", docs):
        path.chmod(0o755 if path.is_dir() else 0o644)
        os.utime(path, (1700000000, 1700000000))
    basic, indexed = root / "basic.aiarc", root / "index.aiarc"
    command(cli, "pack", src, "--output", basic, "--json").check_returncode()
    command(cli, "index", basic, "--include", "docs", "--output", indexed, "--json").check_returncode()
    return indexed


def remote(cli, origin, stats_path, action, params, scenario="normal", options=(), allow=True):
    with origin.lock:
        origin.events = []
        origin.scenario = scenario
    url = f"http://127.0.0.1:{origin.server_port}/fixture.aiarc?token={QUERY_MARKER}"
    args = ["remote", "--allow-host", "127.0.0.1", "--stats", stats_path, *options]
    if allow:
        args.append("--allow-loopback")
    start = time.perf_counter_ns()
    process = command(cli, *args, action, url, *params)
    ms = (time.perf_counter_ns() - start) / 1e6
    with origin.lock:
        events = [e.copy() for e in origin.events]
    stats = json.loads(stats_path.read_bytes()) if stats_path.is_file() else {}
    assert QUERY_MARKER.encode() not in process.stderr and QUERY_MARKER not in str(stats), scenario
    return process, events, stats, ms


def observations(events, stats, bounds):
    ranges = [e["served"] for e in events if e.get("status") == 206]
    received = sum(b - a for a, b in ranges)
    assert stats["requests"] == len(events), (stats, events)
    assert stats["range_requests"] == sum(e["method"] == "GET" and e["range"] is not None for e in events)
    assert stats["bytes_received"] == received, (stats, ranges)
    assert stats["failures"] == sum(e["status"] >= 500 for e in events)
    assert all(e["accept_encoding"] == "identity" for e in events if e["method"] == "GET")
    assert events[0]["range"] == "bytes=0-0"
    assert all(e["if_match"] == TAG for e in events[1:] if e["method"] == "GET")
    return {"requests": len(events), "range_requests": stats["range_requests"],
            "body_bytes": received, "data_section_bytes": sum(overlap(r, bounds[1]) for r in ranges),
            "sqlite_section_bytes": sum(overlap(r, bounds[768]) for r in ranges),
            "cache_hits": stats["cache_hits"], "cache_misses": stats["cache_misses"],
            "coalesced_requests": stats["coalesced_requests"], "coalesced_ranges": stats["coalesced_ranges"],
            "retries": stats["retries"], "failed_attempts": stats["failures"], "source_elapsed_us": stats["elapsed_us"]}


def run(cli, root, trials):
    archive = fixture(cli, root)
    raw = archive.read_bytes()
    bounds = sections(raw)
    start = JA.index("鉱石の".encode())
    stored_ja = raw.index(JA, *bounds[1])
    ja_range = (stored_ja, stored_ja + len(JA))
    calls = [("inspect", "inspect", ["--json"]),
             ("list", "list", ["--prefix", "docs", "--after", "docs", "--limit", "2", "--json"]),
             ("verify_structure", "verify", ["--structure", "--json"]),
             ("metadata", "search", ["docs/en.txt", "--mode", "metadata", "--json"]),
             ("partial_read", "read", ["--path", "docs/ja.md", "--offset", str(start), "--length", "9"]),
             ("adjacent_read", "read", ["--path", "ballast.bin", "--offset", "32768", "--length", "393216"]),
             ("search_en", "search", ["telescope", "--mode", "fulltext", "--json"]),
             ("search_ja", "search", ["鉱石の", "--mode", "fulltext", "--json"])]
    measured, refused, supplemental = {}, {}, {}
    with local_origin(raw) as origin:
        download_ms = []
        for _ in range(trials):
            begin = time.perf_counter_ns()
            conn = HTTPConnection("127.0.0.1", origin.server_port, timeout=10)
            try:
                conn.request("GET", "/fixture.aiarc", headers={"Accept-Encoding": "identity"})
                response = conn.getresponse()
                assert response.status == 200 and response.read() == raw
            finally:
                conn.close()
            download_ms.append(round((time.perf_counter_ns() - begin) / 1e6, 3))
        baseline = {"runs": trials, "requests_per_run": 1, "body_bytes_per_run": len(raw),
                    "median_download_ms": statistics.median(download_ms), "failure_rate": 0.0}

        for label, action, params in calls:
            expected = command(cli, action, archive, *params)
            expected.check_returncode()
            if label == "partial_read":
                assert expected.stdout == "鉱石の".encode()
            if label == "metadata":
                answer = json.loads(expected.stdout)
                assert answer["route"] == ["metadata"] and answer["results"][0]["path"] == "docs/en.txt"
            if label == "verify_structure":
                assert json.loads(expected.stdout)["verified"] == "structure"
            if label.startswith("search_"):
                hit, = json.loads(expected.stdout)["results"]
                assert hit["path"] == ("docs/en.txt" if label == "search_en" else "docs/ja.md")
            if label == "list":
                assert [row["path"] for row in json.loads(expected.stdout)["entries"]] == ["docs/en.txt", "docs/ja.md"]
            rows = []
            for trial in range(trials):
                process, events, stats, ms = remote(cli, origin, root / f"{label}-{trial}.json", action, params)
                assert process.returncode == 0, (label, process.stderr)
                if action == "read":
                    assert process.stdout == expected.stdout
                else:
                    assert json.loads(process.stdout) == json.loads(expected.stdout), label
                data = observations(events, stats, bounds)
                if action != "read":
                    assert data["data_section_bytes"] == 0, (label, data)
                if not label.startswith("search_"):
                    assert data["sqlite_section_bytes"] == 0, (label, data)
                else:
                    assert data["sqlite_section_bytes"] == bounds[768][1] - bounds[768][0], (label, data)
                if label == "partial_read":
                    payload = [e["served"] for e in events if e.get("status") == 206]
                    assert sum(overlap(r, ja_range) for r in payload) == data["data_section_bytes"] == len(JA), data
                if label == "adjacent_read":
                    assert data["coalesced_requests"] > 0 and data["coalesced_ranges"] >= 2, data
                    assert data["cache_hits"] >= data["coalesced_ranges"] - data["coalesced_requests"], data
                assert data["body_bytes"] < len(raw) // 10, (label, data)
                rows.append({"cli_elapsed_ms": round(ms, 3), **data})
            hits = sum(r["cache_hits"] for r in rows)
            accesses = hits + sum(r["cache_misses"] for r in rows)
            measured[label] = {"runs": rows, "median_cli_ms": statistics.median(r["cli_elapsed_ms"] for r in rows),
                               "median_body_bytes": statistics.median(r["body_bytes"] for r in rows),
                               "cache_hit_rate": hits / accesses if accesses else None, "failure_rate": 0.0}

        process, events, stats, _ = remote(cli, origin, root / "stream.json", "read", ["--path", "docs/en.txt"])
        assert process.returncode == 0 and process.stdout == EN, process.stderr
        supplemental["stream_file"] = observations(events, stats, bounds)
        process, events, stats, _ = remote(cli, origin, root / "full.json", "verify", ["--full", "--json"])
        assert process.returncode == 0 and json.loads(process.stdout)["verified"] == "full", process.stderr
        full = observations(events, stats, bounds)
        assert full["data_section_bytes"] == bounds[1][1] - bounds[1][0], full
        assert full["sqlite_section_bytes"] == bounds[768][1] - bounds[768][0], full
        supplemental["verify_full"] = full

        for scenario in ("weak_tag", "missing_tag", "long_tag", "ignored_range", "changed_tag", "changed_length",
                         "precondition_failed", "changed_encoding", "wrong_range", "truncated", "redirect",
                         "no_loopback_opt_in", "transfer_budget", "request_budget"):
            options = {"transfer_budget": ("--max-transfer-bytes", "16"),
                       "request_budget": ("--max-requests", "1")}.get(scenario, ())
            process, events, _, _ = remote(cli, origin, root / (scenario + ".json"), "inspect", ["--json"],
                                           scenario, options, allow=scenario != "no_loopback_opt_in")
            assert process.returncode and not process.stdout, (scenario, process.stderr, events)
            if scenario == "no_loopback_opt_in":
                assert not events
            elif scenario == "request_budget":
                assert 0 < len(events) <= 1
            elif scenario == "transfer_budget":
                assert sum(e["served"][1] - e["served"][0] for e in events if e.get("status") == 206) <= 16
            elif scenario == "redirect":
                assert len(events) == 1
            else:
                assert events and all(e.get("range") for e in events if e["method"] == "GET")
            refused[scenario] = {"exit_code": process.returncode, "origin_requests": len(events)}

        process, events, stats, _ = remote(cli, origin, root / "no-head.json", "inspect", ["--json"], "no_head")
        assert process.returncode == 0 and all(e["method"] == "GET" for e in events), process.stderr
        supplemental["no_head"] = observations(events, stats, bounds)

        process, events, stats, _ = remote(cli, origin, root / "retry.json", "inspect", ["--json"], "unavailable_once")
        assert process.returncode == 0 and stats["retries"] == 1 and stats["failures"] == 1, (process.stderr, stats)
        assert events[1]["status"] == 503 and events[2]["range"] == events[1]["range"]
        supplemental["transient_503"] = observations(events, stats, bounds)

        for label, action, params in calls:
            if label not in ("partial_read", "search_ja"):
                continue
            if label == "partial_read":
                begin = raw.index(JA)
                length = len(JA)
            else:
                begin, stop = bounds[768]
                length = stop - begin
            with origin.lock:
                origin.consumed_target = False
                origin.target_range = f"bytes={begin}-{begin + length - 1}"
            process, events, _, _ = remote(cli, origin, root / f"late-{label}.json", action, params, "after_payload")
            assert origin.consumed_target and process.returncode and not process.stdout, (label, events, process.stderr)
            refused[f"changed_after_{label}"] = {"exit_code": process.returncode, "origin_requests": len(events)}


    return {"finished_utc": datetime.now(timezone.utc).isoformat(), "platform": platform.platform(),
            "python": platform.python_version(),
            "scope": "IPv4 loopback HTTP/1.0, synthetic, each CLI command starts a fresh process and cache",
            "seed": 44001, "archive_bytes": len(raw), "archive_sha256": hashlib.sha256(raw).hexdigest(),
            "release_cli_sha256": hashlib.sha256(cli.read_bytes()).hexdigest(), "trials_per_operation": trials,
            "sections": {"data": bounds[1], "metadata": bounds[2], "sqlite": bounds[768]},
            "full_get_baseline": baseline, "successes": measured, "expected_refusals": refused, "additional_checks": supplemental}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cli", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--trials", type=int, choices=range(1, 21), default=5)
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        result = run(args.cli.resolve(), Path(tmp).resolve(), args.trials)
    output = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
