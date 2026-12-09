"""Exercise the macOS image-search probe against a reproducible synthetic archive."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "experiments/image_search_corpus.py"
TOP_K = 5


def run(binary, *args, success=True):
    result = subprocess.run([binary, *args], capture_output=True, timeout=120)
    if (success and result.returncode != 0) or (not success and result.returncode <= 0):
        raise AssertionError((str(binary), args, result.returncode, result.stderr.decode(errors="replace")))
    if not success and result.stdout:
        raise AssertionError("a rejected search published partial output")
    return result


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def validate_corpus(corpus, manifest):
    assert manifest["schema_version"] == 1
    assert len(manifest["references"]) == len(manifest["queries"]) == 15
    references = manifest["references"] + manifest["duplicates"]
    rows_by_directory = (
        ("source", references + manifest["non_images"]),
        ("queries", manifest["queries"]),
    )
    for directory, rows in rows_by_directory:
        folder = corpus / directory
        names = {row["path"] for row in rows}
        assert len(rows) == len(names) and {entry.name for entry in folder.iterdir()} == names
        for row in rows:
            entry = folder / row["path"]
            assert entry.is_file() and not entry.is_symlink()
            assert digest(entry) == row["sha256"], row
    assert {row["sha256"] for row in references}.isdisjoint(
        row["sha256"] for row in manifest["queries"]
    )
    originals = {row["path"]: row for row in manifest["references"]}
    for duplicate in manifest["duplicates"]:
        original = originals[duplicate["of"]]
        assert (duplicate["family"], duplicate["sha256"]) == (original["family"], original["sha256"])
    return {row["path"]: row["family"] for row in references}


def verify_originals(cli, archive, source):
    receipt = json.loads(run(cli, "verify", archive, "--full", "--json").stdout)
    assert receipt["verified"] == "full", receipt
    page = json.loads(run(cli, "list", archive, "--limit", "1000", "--json").stdout)
    paths = sorted(entry.name for entry in source.iterdir())
    assert page["next_cursor"] is None and [row["path"] for row in page["entries"]] == paths
    for entry in page["entries"]:
        path = entry["path"]
        original = (source / path).read_bytes()
        assert entry["kind"] == "file" and entry["id"] > 0 and entry["size"] == len(original)
        assert len(entry["content_digest"]) == 64
        assert run(cli, "read", archive, "--path", path).stdout == original, path
    return {row["path"]: row for row in page["entries"]}


def nonnegative_number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def validate_search(cli, archive, source, entries, families, expected, response):
    assert response["schema_version"] == 1
    model = response["model"]
    assert model["id"] == "apple-vision-feature-print" and model["revision"] == 2
    assert type(model["elements"]) is int and model["elements"] > 0 and model["preprocessing"]
    assert nonnegative_number(response["index_ms"])
    coverage = response["coverage"]
    assert coverage["candidates"] == len(families)
    assert coverage["indexed"] == len(families) and coverage["invalid"] == coverage["limited"] == 0
    queries = response["queries"]
    assert [query["query"] for query in queries] == [row["path"] for row in expected]
    verified_ranges = set()
    for query in queries:
        assert nonnegative_number(query["query_ms"])
        hits = query["results"]
        paths = [hit["path"] for hit in hits]
        assert len(paths) == len(set(paths)) == TOP_K
        ranking = []
        for hit in hits:
            path = hit["path"]
            assert path in families, path
            entry = entries[path]
            size = entry["size"]
            assert (hit["file_id"], hit["source_digest"]) == (entry["id"], entry["content_digest"])
            assert hit["locator"] == {"type": "byte_range", "start": 0, "end": size}
            assert nonnegative_number(hit["distance"])
            ranking.append((hit["distance"], entry["id"]))
            if path not in verified_ranges:
                assert run(
                    cli, "read", archive, "--path", path, "--offset", "0", "--length", str(size)
                ).stdout == (source / path).read_bytes(), path
                verified_ranges.add(path)
        assert ranking == sorted(ranking), query
    return len(verified_ranges)


def quality(expected, rankings, families):
    counts = {"top_1": 0, "top_3": 0, "queries": len(expected)}
    for query, paths in zip(expected, rankings, strict=True):
        matches = [families[path] == query["family"] for path in paths[:3]]
        counts["top_1"] += matches[0]
        counts["top_3"] += any(matches)
    return counts


def verify_duplicates(probe, archive, source, entries, duplicates):
    checked = []
    for duplicate in duplicates:
        paths = {duplicate["of"], duplicate["path"]}
        response = json.loads(run(probe, archive, source / duplicate["of"]).stdout)
        hits = [hit for hit in response["queries"][0]["results"] if hit["path"] in paths]
        assert {hit["path"] for hit in hits} == paths, hits
        assert [hit["file_id"] for hit in hits] == sorted(entries[path]["id"] for path in paths), hits
        assert hits[0]["distance"] == hits[1]["distance"], hits
        checked.append({"paths": [hit["path"] for hit in hits], "distance": hits[0]["distance"]})
    return checked


def negative_checks(cli, probe, work, archive, query):
    invalid = work / "invalid.png"
    invalid.write_bytes(b"not a PNG")
    bad_query = run(probe, archive, invalid, success=False)
    incomplete = work / "no-iend.png"
    incomplete.write_bytes(query.read_bytes()[:-12])
    incomplete_query = run(probe, archive, incomplete, success=False)
    truncated = work / "truncated.aiarc"
    truncated.write_bytes(archive.read_bytes()[:-1])
    bad_archive = run(probe, truncated, query, success=False)
    too_many = run(probe, archive, *([query] * 33), success=False)
    assert (bad_query.returncode, incomplete_query.returncode, bad_archive.returncode,
            too_many.returncode) == (3, 3, 3, 7)

    source = work / "bounded-input"
    source.mkdir()
    (source / "valid.png").write_bytes(query.read_bytes())
    (source / "broken.png").write_bytes(invalid.read_bytes())
    with (source / "oversized.png").open("xb") as large:
        large.truncate((4 << 20) + 1)
    bounded = work / "bounded.aiarc"
    run(cli, "pack", source, "--output", bounded)
    receipt = json.loads(run(probe, bounded, query).stdout)
    counts = receipt["coverage"]
    assert (counts["candidates"], counts["indexed"], counts["invalid"], counts["limited"]) == (3, 1, 1, 1)
    matches = receipt["queries"][0]["results"]
    assert len(matches) == 1 and matches[0]["path"] == "valid.png"
    return {
        "invalid_image_query_exit": bad_query.returncode,
        "truncated_image_query_exit": incomplete_query.returncode,
        "truncated_archive_exit": bad_archive.returncode,
        "too_many_queries_exit": too_many.returncode,
        "malformed_and_oversized_image_coverage": counts,
    }


def evaluate(cli, probe, work):
    corpus = work / "corpus"
    run(sys.executable, GENERATOR, corpus)
    manifest_path = corpus / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    families = validate_corpus(corpus, manifest)
    source = corpus / "source"
    archive = work / "images.aiarc"
    run(cli, "pack", source, "--output", archive)
    archive_sha256 = digest(archive)
    entries = verify_originals(cli, archive, source)
    queries = [corpus / "queries" / row["path"] for row in manifest["queries"]]
    rank_start = time.perf_counter_ns()
    baseline = [path for path in entries if path in families][:TOP_K]
    baseline_ms = (time.perf_counter_ns() - rank_start) / 1e6
    wall_start = time.perf_counter_ns()
    response = json.loads(run(probe, archive, *queries).stdout)
    wall_ms = (time.perf_counter_ns() - wall_start) / 1e6
    verified_ranges = validate_search(cli, archive, source, entries, families, manifest["queries"], response)
    rankings = [[hit["path"] for hit in query["results"]] for query in response["queries"]]
    timings = sorted(query["query_ms"] for query in response["queries"])
    duplicates = verify_duplicates(probe, archive, source, entries, manifest["duplicates"])
    negatives = negative_checks(cli, probe, work, archive, queries[0])
    assert digest(archive) == archive_sha256, "image search modified the original archive"
    return {
        "schema_version": 1,
        "platform": platform.platform(),
        "corpus_manifest_sha256": digest(manifest_path),
        "corpus": manifest,
        "cli_sha256": digest(cli),
        "probe_sha256": digest(probe),
        "archive_sha256": archive_sha256,
        "archive_bytes": archive.stat().st_size,
        "originals_verified": len(entries),
        "result_ranges_verified": verified_ranges,
        "duplicate_tie_checks": duplicates,
        "vision": {
            **quality(manifest["queries"], rankings, families),
            "batch_wall_ms": wall_ms,
            "query_median_ms": statistics.median(timings),
            "query_p95_ms": timings[math.ceil(0.95 * len(timings)) - 1],
        },
        "archive_order": {
            **quality(manifest["queries"], [baseline] * len(queries), families),
            "selected_paths": baseline,
            "selection_ms": baseline_ms,
        },
        "probe": response,
        "negative_checks": negatives,
    }


def main():
    if not __debug__:
        raise RuntimeError("image-search validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("probe", type=Path)
    parser.add_argument("--json", type=Path, help="write a new JSON receipt")
    args = parser.parse_args()
    cli, probe = (path.resolve(strict=True) for path in (args.cli, args.probe))
    with tempfile.TemporaryDirectory(prefix="aiarc-image-search-") as temporary:
        receipt = evaluate(cli, probe, Path(temporary).resolve())
    text = json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
