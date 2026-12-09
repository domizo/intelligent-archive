"""Compare lexical and hybrid text search on independently generated archive images."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time

from image_search import GENERATOR, TOP_K, digest, nonnegative_number, run, validate_corpus, verify_originals


# Descriptions come from the features drawn by the corpus generator. They are
# fixed across modes and chosen without looking at the classifier's labels.
DESCRIPTIONS = {
    "mountains": ("mountain", "snow-covered peaks", "a rocky alpine landscape"),
    "skyline": ("city skyline", "tall buildings with lit windows", "an urban horizon at dusk"),
    "orchard": ("orchard", "fruit trees with apples", "a grove with fruit on the branches"),
    "sailboat": ("sailboat", "a vessel with sails on the water", "a small craft driven by wind"),
    "flower": ("flower", "a blossom with colorful petals", "a plant with a bloom and broad leaves"),
}
OOV_QUERY = "qqqvvvzzzxxyyy"


def queries_for(families):
    assert set(families.values()) == set(DESCRIPTIONS)
    queries = [
        {"query": text, "family": family, "variant": "literal" if index == 0 else "description"}
        for family, descriptions in DESCRIPTIONS.items()
        for index, text in enumerate(descriptions)
    ]
    assert len(queries) == len({row["query"] for row in queries}) == 15
    return queries


def rate(queries, rankings, families):
    counts = {"top_1": 0, "top_3": 0, "queries_with_hits": 0, "queries": len(queries)}
    for query, ranking in zip(queries, rankings, strict=True):
        correct = [families[path] == query["family"] for path in ranking[:3]]
        counts["top_1"] += bool(correct and correct[0])
        counts["top_3"] += any(correct)
        counts["queries_with_hits"] += bool(ranking)
    return counts


def measure(probe, archive, mode, queries):
    start = time.perf_counter_ns()
    response = json.loads(run(probe, archive, "--mode", mode, *queries).stdout)
    return response, (time.perf_counter_ns() - start) / 1e6


def unit_interval(value):
    return nonnegative_number(value) and value <= 1.00001


def validate_response(response, mode, requested_queries, entries, families):
    assert response["schema_version"] == 1
    classifier = response["classifier"]
    assert (classifier["id"], classifier["revision"]) == ("apple-vision-classification", 2)
    if mode == "lexical":
        assert response["text_model"] is None
    else:
        assert response["text_model"]["id"] == "apple-word-en"
    assert nonnegative_number(response["index_ms"])
    coverage = response["coverage"]
    assert coverage["candidates"] == len(families)
    assert coverage["invalid"] == coverage["limited"] == 0
    assert 0 < coverage["indexed"] <= len(families)
    assert coverage["indexed"] + coverage.get("unlabeled", 0) == coverage["candidates"]

    rows = response["queries"]
    assert [row["query"] for row in rows] == requested_queries
    allowed_routes = {"lexical"} if mode == "lexical" else {"hybrid", "lexical_no_embedding"}
    for row in rows:
        route = row["route"]
        assert route in allowed_routes and nonnegative_number(row["query_ms"]), row
        hits = row["results"]
        paths = [hit["path"] for hit in hits]
        assert len(paths) == len(set(paths)) <= TOP_K
        order = []
        for hit in hits:
            path = hit["path"]
            assert path in families, path
            entry = entries[path]
            assert (hit["file_id"], hit["source_digest"]) == (entry["id"], entry["content_digest"])
            assert hit["locator"] == {"type": "byte_range", "start": 0, "end": entry["size"]}
            assert hit["label"] and len(hit["label"].encode()) <= 255
            assert unit_interval(hit["confidence"]) and unit_interval(hit["lexical"])
            cosine = hit["cosine"]
            if route != "hybrid":
                assert cosine is None
            elif cosine is not None:
                assert type(cosine) in (int, float) and math.isfinite(cosine) and abs(cosine) <= 1.00001
            assert unit_interval(hit["score"]) and hit["score"] > 0
            order.append((-hit["score"], hit["file_id"]))
        assert order == sorted(order), row


def verify_result_ranges(cli, archive, source, responses):
    checked = set()
    for response in responses:
        for query in response["queries"]:
            for hit in query["results"]:
                path = hit["path"]
                if path in checked:
                    continue
                locator = hit["locator"]
                actual = run(cli, "read", archive, "--path", path,
                             "--offset", str(locator["start"]),
                             "--length", str(locator["end"] - locator["start"])).stdout
                assert actual == (source / path).read_bytes(), path
                checked.add(path)
    return sorted(checked)


def summarize(queries, response, families, elapsed):
    rows = response["queries"][:len(queries)]
    rankings = [[hit["path"] for hit in row["results"]] for row in rows]
    timings = sorted(row["query_ms"] for row in rows)
    by_variant = {}
    for variant in ("literal", "description"):
        subset = [(query, ranking) for query, ranking in zip(queries, rankings, strict=True)
                  if query["variant"] == variant]
        by_variant[variant] = rate([query for query, _ in subset],
                                   [ranking for _, ranking in subset], families)
    return {
        **rate(queries, rankings, families),
        "by_variant": by_variant,
        "routes": dict(Counter(row["route"] for row in rows)),
        "batch_wall_ms": elapsed,
        "query_median_ms": statistics.median(timings),
        "query_p95_ms": timings[math.ceil(0.95 * len(timings)) - 1],
    }


def verify_rejections(cli, probe, archive, source, work):
    broken = work / "invalid.aiarc"
    broken.write_bytes(b"not an archive")
    truncated = work / "truncated.aiarc"
    truncated.write_bytes(archive.read_bytes()[:-1])
    cases = {
        "invalid_archive": (broken, ["mountain"], None),
        "truncated_archive": (truncated, ["mountain"], None),
        "blank_query": (archive, ["  "], 7),
        "long_query": (archive, ["a" * 513], 6),
        "too_many_queries": (archive, ["mountain"] * 33, 7),
    }
    exits = {}
    for name, (candidate, query, expected_exit) in cases.items():
        result = run(probe, candidate, "--mode", "lexical", *query, success=False)
        if expected_exit is not None:
            assert result.returncode == expected_exit, (name, result.returncode)
        exits[name] = result.returncode

    input_root = work / "bounded-input"
    input_root.mkdir()
    sample = min(source.glob("*.png"))
    (input_root / "valid.png").write_bytes(sample.read_bytes())
    (input_root / "corrupt.png").write_bytes(b"not a PNG")
    with (input_root / "oversized.png").open("xb") as oversized:
        oversized.truncate((4 << 20) + 1)
    bounded = work / "bounded.aiarc"
    run(cli, "pack", input_root, "--output", bounded)
    response, _ = measure(probe, bounded, "lexical", [OOV_QUERY])
    coverage = response["coverage"]
    assert (coverage["candidates"], coverage["invalid"], coverage["limited"]) == (3, 1, 1)
    assert coverage["indexed"] + coverage.get("unlabeled", 0) == 1
    return {"exit_codes": exits, "malformed_and_oversized_image_coverage": coverage}


def evaluate(cli, probe, work):
    corpus = work / "corpus"
    run(sys.executable, GENERATOR, corpus)
    manifest_path = corpus / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    families = validate_corpus(corpus, manifest)
    queries = queries_for(families)
    source = corpus / "source"
    archive = work / "images.aiarc"
    run(cli, "pack", source, "--output", archive)
    source_archive = digest(archive)
    entries = verify_originals(cli, archive, source)
    requested_queries = [row["query"] for row in queries] + [OOV_QUERY]

    responses = {}
    scores = {}
    for mode in ("lexical", "hybrid"):
        response, elapsed = measure(probe, archive, mode, requested_queries)
        validate_response(response, mode, requested_queries, entries, families)
        responses[mode] = response
        scores[mode] = summarize(queries, response, families, elapsed)
        sentinel = response["queries"][-1]
        assert sentinel["route"] == ("lexical" if mode == "lexical" else "lexical_no_embedding")
        assert sentinel["results"] == [], sentinel

    ranges = verify_result_ranges(cli, archive, source, responses.values())
    baseline = [path for path in entries if path in families][:TOP_K]
    scores["archive_order"] = {**rate(queries, [baseline] * len(queries), families), "paths": baseline}
    negatives = verify_rejections(cli, probe, archive, source, work)
    assert digest(archive) == source_archive
    return {
        "schema_version": 1,
        "platform": platform.platform(),
        "archive_sha256": source_archive,
        "archive_bytes": archive.stat().st_size,
        "cli_sha256": digest(cli),
        "probe_sha256": digest(probe),
        "corpus_manifest_sha256": digest(manifest_path),
        "corpus": manifest,
        "originals_verified": len(entries),
        "result_ranges_verified": ranges,
        "expected_queries": queries,
        "scores": scores,
        "responses": responses,
        "negative_checks": negatives,
    }


def main():
    if not __debug__:
        raise RuntimeError("text-to-image search evaluation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("probe", type=Path)
    parser.add_argument("--json", type=Path, help="write a new JSON receipt")
    args = parser.parse_args()
    cli, probe = (path.resolve(strict=True) for path in (args.cli, args.probe))
    with tempfile.TemporaryDirectory(prefix="aiarc-text-image-search-") as temporary:
        receipt = evaluate(cli, probe, Path(temporary).resolve())
    text = json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
