"""Evaluate local PSD layer search against synthetic documents and Core locators."""

import argparse
import json
import math
from pathlib import Path
import platform
import statistics
import struct
import sys
import tempfile
import time

from image_search import ROOT, TOP_K, digest, nonnegative_number, run, verify_originals


GENERATOR = ROOT / "experiments/psd_search_corpus.py"
PROBE = ROOT / "experiments/psd_search.py"
MAX_PSD_BYTES = 8 << 20
MAX_QUERY_BYTES = 512
MAX_QUERIES = 32


def validate_corpus(corpus, manifest):
    assert manifest["schema_version"] == 1
    documents = manifest["documents"]
    controls = manifest["non_psd"]
    source = corpus / "source"
    assert documents and controls and manifest["queries"]
    files = documents + controls
    names = {record["path"] for record in files}
    assert len(names) == len(files) and {path.name for path in source.iterdir()} == names
    for record in files:
        path = source / record["path"]
        assert path.name == record["path"] and path.is_file() and not path.is_symlink(), record
        assert digest(path) == record["sha256"], record

    layers = {}
    for document in documents:
        path = document["path"]
        assert Path(path).suffix.lower() == ".psd" and document["layers"]
        for index, layer in enumerate(document["layers"]):
            assert layer["names"] and layer["names"][-1] == layer["name"], layer
            assert type(layer["visible"]) is bool
            assert layer.get("index", index) == index
            names = tuple(layer["names"])
            assert (path, names) not in layers, layer
            layers[path, names] = (index, layer)

    assert any(layer["visible"] for _, layer in layers.values())
    assert any(not layer["visible"] for _, layer in layers.values())
    assert any(len(names) > 1 for _, names in layers)
    assert len({row["query"] for row in manifest["queries"]}) == len(manifest["queries"])
    assert {"en", "ja"} <= {row["language"] for row in manifest["queries"] if row["matches"]}
    assert any(not row["matches"] for row in manifest["queries"])
    for row in manifest["queries"]:
        matches = expected_matches(row)
        assert len(matches) == len(row["matches"]) <= TOP_K, row
        assert all(key in layers and layers[key][1]["visible"] for key in matches), row
    return layers


def expected_matches(row):
    return {(match["path"], tuple(match["names"])) for match in row["matches"]}


def quality(queries, rankings):
    def count(pairs):
        counts = dict(positive=0, negative=0, top_1=0, top_3=0, correct_empty=0)
        for row, ranking in pairs:
            wanted = expected_matches(row)
            if wanted:
                counts["positive"] += 1
                counts["top_1"] += bool(wanted.intersection(ranking[:1]))
                counts["top_3"] += bool(wanted.intersection(ranking[:3]))
            else:
                counts["negative"] += 1
                counts["correct_empty"] += not ranking
        return counts

    pairs = list(zip(queries, rankings, strict=True))
    return {
        **count(pairs),
        "per_language": {
            language: count([(row, ranking) for row, ranking in pairs if row["language"] == language])
            for language in sorted({row["language"] for row in queries})
        },
    }


def validate_search(cli, archive, source, entries, manifest, layers, response):
    assert response["schema_version"] == 1
    assert response["backend"]["id"] and response["backend"]["version"]
    assert nonnegative_number(response["index_ms"])

    coverage = response["coverage"]
    paths = [row["path"] for row in manifest["documents"]]
    assert coverage["candidates"] == coverage["indexed"] == len(paths), coverage
    assert coverage["invalid"] == coverage["limited"] == 0, coverage
    assert coverage["original_bytes_read"] == sum(entries[path]["size"] for path in paths), coverage
    visible = sum(layer["visible"] for _, layer in layers.values())
    assert (coverage["visible_layers"], coverage["hidden_layers"]) == (visible, len(layers) - visible)

    expected = manifest["queries"]
    actual = response["queries"]
    assert [row["query"] for row in actual] == [row["query"] for row in expected]
    rankings = []
    verified_ranges = set()
    verified_hits = 0
    for row, query in zip(expected, actual, strict=True):
        assert nonnegative_number(query["query_ms"])
        ranking = []
        order = []
        for hit in query["results"]:
            path = hit["path"]
            names = tuple(hit["layer"]["path"])
            assert (path, names) in layers, hit
            index, layer = layers[path, names]
            assert layer["visible"] and hit["layer"]["name"] == layer["name"], hit
            assert type(hit["layer"]["index"]) is int and hit["layer"]["index"] == index, hit
            for field in ("kind", "bounds"):
                if field in hit["layer"]:
                    assert hit["layer"][field] == layer[field], hit
            entry = entries[path]
            size = entry["size"]
            assert (hit["file_id"], hit["source_digest"]) == (entry["id"], entry["content_digest"]), hit
            assert hit["locator"] == {"type": "byte_range", "start": 0, "end": size}, hit
            score = hit["score"]
            assert type(score) in (int, float) and math.isfinite(score), hit
            order.append((score, entry["id"], index))
            ranking.append((path, names))
            if path not in verified_ranges:
                assert run(
                    cli, "read", archive, "--path", path, "--offset", "0", "--length", str(size)
                ).stdout == (source / path).read_bytes(), path
                verified_ranges.add(path)
            verified_hits += 1
        assert order == sorted(order), query
        assert len(ranking) == len(set(ranking)) <= TOP_K, query
        assert set(ranking) == expected_matches(row), (row, query)
        rankings.append(ranking)
    return rankings, len(verified_ranges), verified_hits


def negative_checks(cli, probe, archive, sample, query, work):
    truncated = work / "truncated.aiarc"
    truncated.write_bytes(archive.read_bytes()[:-1])
    rejected = {
        "truncated_archive": (truncated, query),
        "blank_query": (archive, "  "),
        "punctuation_query": (archive, "!?*()"),
        "too_many_queries": (archive, *([query] * (MAX_QUERIES + 1))),
        "query_utf8_limit": (archive, "索" * (MAX_QUERY_BYTES // 3 + 1)),
        "query_component_limit": (archive, " ".join(["word"] * 33)),
    }
    exits = {reason: run(sys.executable, "-B", probe, *args, success=False).returncode
             for reason, args in rejected.items()}

    literal = f"{query} OR zznonmatchtoken"
    safe = json.loads(run(sys.executable, "-B", probe, archive, query, literal).stdout)
    assert safe["queries"][0]["results"] and not safe["queries"][1]["results"], safe

    source = work / "bounded-input"
    source.mkdir()
    original = sample.read_bytes()
    (source / "valid.psd").write_bytes(original)
    malformed = original[:25]
    (source / "truncated.psd").write_bytes(malformed)
    invalid_section = bytearray(original)
    struct.pack_into(">I", invalid_section, 26, len(original))
    (source / "section-outside-document.psd").write_bytes(invalid_section)
    large_canvas = bytearray(original)
    struct.pack_into(">I", large_canvas, 18, 4097)
    (source / "canvas-limit.psd").write_bytes(large_canvas)
    unsupported = bytearray(original)
    struct.pack_into(">H", unsupported, 4, 2)
    (source / "unsupported-version.psd").write_bytes(unsupported)
    with (source / "oversized.psd").open("xb") as large:
        large.truncate(MAX_PSD_BYTES + 1)
    bounded = work / "bounded.aiarc"
    run(cli, "pack", source, "--output", bounded)
    receipt = json.loads(run(sys.executable, "-B", probe, bounded, query).stdout)
    coverage = receipt["coverage"]
    counts = tuple(coverage[key] for key in ("candidates", "indexed", "invalid", "limited"))
    assert counts == (6, 1, 3, 2), coverage
    assert coverage["original_bytes_read"] == 4 * len(original) + len(malformed), coverage
    matches = receipt["queries"][0]["results"]
    assert matches and {hit["path"] for hit in matches} == {"valid.psd"}, matches
    return {
        "exit_codes": exits,
        "fts_operator_treated_literally": True,
        "malformed_and_oversized_psd_coverage": coverage,
    }


def evaluate(cli, probe, work):
    corpus = work / "corpus"
    run(sys.executable, "-B", GENERATOR, corpus)
    manifest_path = corpus / "manifest.json"
    manifest_sha256 = digest(manifest_path)
    manifest = json.loads(manifest_path.read_bytes())
    layers = validate_corpus(corpus, manifest)
    source = corpus / "source"
    archive = work / "designs.aiarc"
    run(cli, "pack", source, "--output", archive)
    archive_sha256 = digest(archive)
    entries = verify_originals(cli, archive, source)
    queries = manifest["queries"]

    # The baseline shows the first visible layers without using the query text.
    baseline = sorted(
        [key for key, (_, layer) in layers.items() if layer["visible"]],
        key=lambda key: (entries[key[0]]["id"], layers[key][0]),
    )[:TOP_K]
    query_texts = [row["query"] for row in queries]
    start = time.perf_counter_ns()
    response = json.loads(run(sys.executable, "-B", probe, archive, *query_texts).stdout)
    wall_ms = (time.perf_counter_ns() - start) / 1e6
    rankings, ranges, hits = validate_search(cli, archive, source, entries, manifest, layers, response)
    timings = sorted(query["query_ms"] for query in response["queries"])
    control = next(row for row in queries if row["language"] == "en" and row["matches"])
    sample = source / control["matches"][0]["path"]
    negatives = negative_checks(cli, probe, archive, sample, control["query"], work)
    assert digest(archive) == archive_sha256, "PSD search modified the original archive"
    assert digest(manifest_path) == manifest_sha256, "PSD search modified the manifest"
    validate_corpus(corpus, manifest)
    return {
        "schema_version": 1,
        "platform": platform.platform(),
        "corpus_manifest_sha256": manifest_sha256,
        "corpus": manifest,
        "cli_sha256": digest(cli),
        "probe_sha256": digest(probe),
        "archive_sha256": archive_sha256,
        "archive_bytes": archive.stat().st_size,
        "originals_verified": len(entries),
        "result_ranges_verified": ranges,
        "result_hits_verified": hits,
        "layer_search": {
            **quality(queries, rankings),
            "batch_wall_ms": wall_ms,
            "query_median_ms": statistics.median(timings),
            "query_p95_ms": timings[math.ceil(0.95 * len(timings)) - 1],
        },
        "archive_order": {
            **quality(queries, [baseline] * len(queries)),
            "selected_layers": [{"path": path, "names": names} for path, names in baseline],
        },
        "probe": response,
        "negative_checks": negatives,
    }


def main():
    if not __debug__:
        raise RuntimeError("PSD search validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--probe", type=Path, default=PROBE)
    parser.add_argument("--json", type=Path, help="write a new JSON receipt")
    args = parser.parse_args()
    cli, probe = (path.resolve(strict=True) for path in (args.cli, args.probe))
    with tempfile.TemporaryDirectory(prefix="aiarc-psd-search-") as temporary:
        receipt = evaluate(cli, probe, Path(temporary).resolve())
    output = json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as stream:
            stream.write(output)
    print(output, end="")


if __name__ == "__main__":
    main()
