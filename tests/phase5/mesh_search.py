"""Evaluate the local mesh-search probe against a reproducible synthetic archive."""

import argparse
import json
import math
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time

from image_search import ROOT, TOP_K, digest, nonnegative_number, quality, run, verify_originals


GENERATOR = ROOT / "experiments/mesh_search_corpus.py"
PROBE = ROOT / "experiments/mesh_search.py"
FAMILIES = {"box", "sphere", "cone", "cylinder", "torus"}
MAX_OBJ_BYTES = 4 << 20


def validate_corpus(corpus, manifest):
    assert manifest["schema_version"] == 1
    references, queries = manifest["references"], manifest["queries"]
    assert len(references) == len(queries) == 15
    for rows in (references, queries):
        assert {row["family"] for row in rows} == FAMILIES
        assert all(sum(row["family"] == family for row in rows) == 3 for family in FAMILIES)
        assert all(Path(row["path"]).suffix == ".obj" for row in rows)
    non_mesh = manifest["non_mesh"]
    assert len(non_mesh) == 1 and Path(non_mesh[0]["path"]).suffix.lower() != ".obj"
    for directory, rows in (("source", references + non_mesh), ("queries", queries)):
        folder = corpus / directory
        names = {row["path"] for row in rows}
        assert len(rows) == len(names) and {entry.name for entry in folder.iterdir()} == names
        for row in rows:
            entry = folder / row["path"]
            assert row["path"] == entry.name and entry.is_file() and not entry.is_symlink(), row
            assert digest(entry) == row["sha256"], row
    reference_hashes = {row["sha256"] for row in references}
    query_hashes = {row["sha256"] for row in queries}
    assert len(reference_hashes) == len(query_hashes) == 15
    assert reference_hashes.isdisjoint(query_hashes)
    return {row["path"]: row["family"] for row in references}


def validate_search(cli, archive, source, entries, candidates, expected, response):
    assert response["schema_version"] == 1
    assert response["descriptor"]["id"] == "surface-distance-distribution"
    backend = response["backend"]
    assert backend["id"] == "blender" and backend["version"]
    assert nonnegative_number(response["index_ms"])
    coverage = response["coverage"]
    assert coverage["candidates"] == coverage["indexed"] == len(candidates)
    assert coverage["invalid"] == coverage["limited"] == 0
    assert coverage["original_bytes_read"] == sum(entries[path]["size"] for path in candidates)
    queries = response["queries"]
    assert [query["query"] for query in queries] == [path.name for path in expected]
    verified_ranges = set()
    for query in queries:
        assert nonnegative_number(query["query_ms"])
        hits = query["results"]
        paths = [hit["path"] for hit in hits]
        assert len(paths) == len(set(paths)) == min(TOP_K, len(candidates))
        ranking = []
        for hit in hits:
            path = hit["path"]
            assert path in candidates, hit
            entry = entries[path]
            size = entry["size"]
            assert (hit["file_id"], hit["source_digest"]) == (entry["id"], entry["content_digest"])
            assert hit["locator"] == {"type": "byte_range", "start": 0, "end": size}
            assert nonnegative_number(hit["distance"]), hit
            ranking.append((hit["distance"], entry["id"]))
            if path not in verified_ranges:
                assert run(
                    cli, "read", archive, "--path", path, "--offset", "0", "--length", str(size)
                ).stdout == (source / path).read_bytes(), path
                verified_ranges.add(path)
        assert ranking == sorted(ranking), query
    return len(verified_ranges)


def rigid_scale_check(cli, probe, work):
    """Measure exact invariance separately from within-family retrieval."""
    source = work / "invariance"
    source.mkdir()
    reference = [(0, 0, 0), (2, 0, 0), (0, 3, 0), (0, 0, 5)]
    control = reference[:-1] + [(1, 2, 1)]
    transformed = [(11 - 3 * y, 17 + 3 * x, -7 + 3 * z) for x, y, z in reference]
    faces = "f 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n"

    def write_obj(path, vertices):
        lines = (f"v {x} {y} {z}\n" for x, y, z in vertices)
        path.write_text("".join(lines) + faces, encoding="ascii")

    write_obj(source / "reference.obj", reference)
    write_obj(source / "control.obj", control)
    query = work / "transformed.obj"
    write_obj(query, transformed)
    archive = work / "invariance.aiarc"
    run(cli, "pack", source, "--output", archive)
    entries = verify_originals(cli, archive, source)
    response = json.loads(run(sys.executable, probe, archive, query).stdout)
    validate_search(cli, archive, source, entries, set(entries), [query], response)
    reference_hit, control_hit = response["queries"][0]["results"]
    assert reference_hit["path"] == "reference.obj" and control_hit["path"] == "control.obj"
    assert reference_hit["distance"] <= 5e-5 < control_hit["distance"], (reference_hit, control_hit)
    return {
        "transformed_reference_distance": reference_hit["distance"],
        "different_geometry_distance": control_hit["distance"],
        "query_transform": {
            "rotation_z_degrees": 90,
            "uniform_scale": 3,
            "translation": [11, 17, -7],
        },
    }


def negative_checks(cli, probe, work, archive, query):
    invalid = work / "invalid.obj"
    invalid.write_bytes(b"not an OBJ\n")
    external = work / "external.obj"
    external.write_bytes(b"mtllib material.mtl\n" + query.read_bytes())
    truncated = work / "truncated.aiarc"
    truncated.write_bytes(archive.read_bytes()[:-1])
    exits = {
        "invalid_query_exit": run(sys.executable, probe, archive, invalid, success=False).returncode,
        "material_directive_query_exit": run(
            sys.executable, probe, archive, external, success=False
        ).returncode,
        "truncated_archive_exit": run(sys.executable, probe, truncated, query, success=False).returncode,
        "too_many_queries_exit": run(
            sys.executable, probe, archive, *([query] * 33), success=False
        ).returncode,
    }
    if getattr(os, "O_NOFOLLOW", 0):
        link = work / "linked-query.obj"
        link.symlink_to(query)
        exits["symlink_query_exit"] = run(
            sys.executable, probe, archive, link, success=False
        ).returncode

    source = work / "bounded-input"
    source.mkdir()
    (source / "valid.obj").write_bytes(query.read_bytes())
    (source / "broken.obj").write_bytes(invalid.read_bytes())
    flat = b"v 0 0 0\nv 1 1 1\nv 2 2 2\nf 1 2 3\n"
    (source / "zero-area.obj").write_bytes(flat)
    with (source / "oversized.obj").open("xb") as large:
        large.truncate(MAX_OBJ_BYTES + 1)
    bounded = work / "bounded.aiarc"
    run(cli, "pack", source, "--output", bounded)
    receipt = json.loads(run(sys.executable, probe, bounded, query).stdout)
    coverage = receipt["coverage"]
    counts = tuple(coverage[key] for key in ("candidates", "indexed", "invalid", "limited"))
    assert counts == (4, 1, 2, 1), coverage
    assert coverage["original_bytes_read"] == (
        query.stat().st_size + invalid.stat().st_size + len(flat)
    ), coverage
    matches = receipt["queries"][0]["results"]
    assert len(matches) == 1 and matches[0]["path"] == "valid.obj", matches
    return {**exits, "malformed_and_oversized_mesh_coverage": coverage}


def evaluate(cli, probe, work):
    corpus = work / "corpus"
    run(sys.executable, "-B", GENERATOR, corpus)
    manifest_path = corpus / "manifest.json"
    manifest_sha256 = digest(manifest_path)
    manifest = json.loads(manifest_path.read_bytes())
    families = validate_corpus(corpus, manifest)
    source = corpus / "source"
    archive = work / "meshes.aiarc"
    run(cli, "pack", source, "--output", archive)
    archive_sha256 = digest(archive)
    entries = verify_originals(cli, archive, source)
    queries = [corpus / "queries" / row["path"] for row in manifest["queries"]]

    rank_start = time.perf_counter_ns()
    baseline = [path for path in entries if path in families][:TOP_K]
    baseline_ms = (time.perf_counter_ns() - rank_start) / 1e6
    wall_start = time.perf_counter_ns()
    response = json.loads(run(sys.executable, probe, archive, *queries).stdout)
    wall_ms = (time.perf_counter_ns() - wall_start) / 1e6
    verified_ranges = validate_search(cli, archive, source, entries, families, queries, response)
    rankings = [[hit["path"] for hit in query["results"]] for query in response["queries"]]
    timings = sorted(query["query_ms"] for query in response["queries"])
    invariance = rigid_scale_check(cli, probe, work)
    negatives = negative_checks(cli, probe, work, archive, queries[0])
    assert digest(archive) == archive_sha256, "mesh search modified the original archive"
    assert digest(manifest_path) == manifest_sha256, "mesh search modified the manifest"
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
        "result_ranges_verified": verified_ranges,
        "shape_search": {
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
        "rigid_scale_check": invariance,
        "probe": response,
        "negative_checks": negatives,
    }


def main():
    if not __debug__:
        raise RuntimeError("mesh-search validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--probe", type=Path, default=PROBE)
    parser.add_argument("--json", type=Path, help="write a new JSON receipt")
    args = parser.parse_args()
    cli, probe = (path.resolve(strict=True) for path in (args.cli, args.probe))
    with tempfile.TemporaryDirectory(prefix="aiarc-mesh-search-") as temporary:
        receipt = evaluate(cli, probe, Path(temporary).resolve())
    output = json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as stream:
            stream.write(output)
    print(output, end="")


if __name__ == "__main__":
    main()
