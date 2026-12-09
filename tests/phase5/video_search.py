"""Evaluate the frame-search probe against a generated, inspectable video archive."""

import argparse
from decimal import Decimal, ROUND_HALF_UP
import json
import math
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time

from image_search import ROOT, TOP_K, digest, nonnegative_number, run, verify_originals


GENERATOR = ROOT / "experiments/video_search_corpus.py"
SAMPLE_INTERVAL_MS = 1000
MAX_VIDEO_BYTES = 16 << 20


def milliseconds(seconds):
    return int((Decimal(seconds) * 1000).to_integral_value(rounding=ROUND_HALF_UP))


def verify_timeline(probe_path, video):
    # Check presentation timestamps independently of the native probe. Our
    # fixtures encode a real frame at each requested millisecond.
    media = json.loads(run(
        "ffprobe", "-v", "error", "-protocol_whitelist", "file",
        "-select_streams", "v:0", "-show_frames", "-show_streams",
        "-show_entries", "frame=best_effort_timestamp_time:stream=codec_name,duration",
        "-of", "json", probe_path,
    ).stdout)
    stream, = media["streams"]
    assert stream["codec_name"] == "h264"
    duration = video["duration_ms"]
    assert milliseconds(stream["duration"]) == duration, video["path"]
    times = {milliseconds(frame["best_effort_timestamp_time"]) for frame in media["frames"]}
    assert min(times) == 0 and max(times) < duration
    expected_grid = set(range(0, duration, SAMPLE_INTERVAL_MS))
    assert expected_grid <= times, video["path"]
    return times


def validate_manifest(corpus, manifest):
    assert manifest["schema_version"] == 1
    videos = manifest["videos"]
    queries = manifest["queries"]
    assert videos and queries
    for directory, rows in (("source", videos), ("queries", queries)):
        folder = corpus / directory
        names = {row["path"] for row in rows}
        assert len(rows) == len(names) and {file.name for file in folder.iterdir()} == names
        for row in rows:
            path = folder / row["path"]
            assert path.is_file() and not path.is_symlink()
            assert digest(path) == row["sha256"], row
    families = set()
    video_metadata = {}
    for video in videos:
        end = 0
        assert type(video["duration_ms"]) is int and video["duration_ms"] > 0
        for scene in video["scenes"]:
            assert type(scene["start_ms"]) is type(scene["end_ms"]) is int
            assert scene["start_ms"] == end < scene["end_ms"]
            end = scene["end_ms"]
            families.add(scene["family"])
        assert end == video["duration_ms"], video["path"]
        video_metadata[video["path"]] = (video, verify_timeline(corpus / "source" / video["path"], video))
    assert {query["family"] for query in queries} == families
    return video_metadata


def validate_search(cli, archive, source, entries, metadata, queries, response):
    assert response["schema_version"] == 1
    assert response["sample_interval_ms"] == SAMPLE_INTERVAL_MS
    model = response["model"]
    assert model["id"] == "apple-vision-feature-print" and model["revision"] == 2
    assert type(model["elements"]) is int and model["elements"] > 0
    assert nonnegative_number(response["index_ms"])
    coverage = response["coverage"]
    assert coverage["candidates"] == coverage["indexed"] == len(metadata)
    assert coverage["invalid"] == coverage["limited"] == 0
    assert coverage["original_bytes_read"] == sum(entries[path]["size"] for path in metadata)
    assert coverage["frames"] == sum(
        len(range(0, video["duration_ms"], SAMPLE_INTERVAL_MS)) for video, _ in metadata.values()
    )
    if "videos" in response:
        actual = {
            video["path"]: (video["file_id"], video["duration_ms"], video["frames"])
            for video in response["videos"]
        }
        assert actual == {
            path: (entries[path]["id"], video["duration_ms"],
                   len(range(0, video["duration_ms"], SAMPLE_INTERVAL_MS)))
            for path, (video, _) in metadata.items()
        }

    rows = response["queries"]
    assert [row["query"] for row in rows] == [query["path"] for query in queries]
    verified_ranges = set()
    verified_frames = set()
    for row in rows:
        hits = row["results"]
        assert len(hits) == min(TOP_K, coverage["frames"])
        assert nonnegative_number(row["query_ms"])
        ranking = []
        requests = set()
        for hit in hits:
            path = hit["path"]
            video, times = metadata[path]
            entry = entries[path]
            assert (hit["file_id"], hit["source_digest"]) == (entry["id"], entry["content_digest"])
            size = entry["size"]
            assert hit["locator"] == {"type": "byte_range", "start": 0, "end": size}
            requested, actual = hit["requested_ms"], hit["actual_ms"]
            assert type(requested) is type(actual) is int
            assert 0 <= requested < video["duration_ms"] and requested % SAMPLE_INTERVAL_MS == 0
            assert actual in times and actual == requested, (path, requested, actual)
            assert (path, requested) not in requests
            requests.add((path, requested))
            verified_frames.add((path, actual))
            assert nonnegative_number(hit["distance"])
            ranking.append((hit["distance"], entry["id"], actual, requested))
            if path not in verified_ranges:
                assert run(
                    cli, "read", archive, "--path", path, "--offset", "0", "--length", str(size)
                ).stdout == (source / path).read_bytes(), path
                verified_ranges.add(path)
        assert ranking == sorted(ranking), row
    return len(verified_ranges), len(verified_frames)


def quality(queries, rankings, metadata):
    scores = {"queries": len(queries), "top_1": 0, "top_3": 0}
    for query, ranking in zip(queries, rankings, strict=True):
        correct = [
            any(scene["family"] == query["family"] and scene["start_ms"] <= actual < scene["end_ms"]
                for scene in metadata[path][0]["scenes"])
            for path, actual in ranking[:3]
        ]
        scores["top_1"] += bool(correct and correct[0])
        scores["top_3"] += any(correct)
    return scores


def negative_checks(cli, probe, work, archive, video, query):
    invalid_archive = work / "invalid.aiarc"
    invalid_archive.write_bytes(b"not an archive")
    truncated = work / "truncated.aiarc"
    truncated.write_bytes(archive.read_bytes()[:-1])
    invalid_query = work / "invalid.png"
    invalid_query.write_bytes(b"not an image")
    cases = [
        ("invalid_archive", invalid_archive, [query], 3),
        ("truncated_archive", truncated, [query], 3),
        ("invalid_image_query", archive, [invalid_query], 3),
        ("missing_query", archive, [], 7),
        ("too_many_queries", archive, [query] * 33, 7),
    ]
    exit_codes = {}
    for name, archive_path, queries, expected in cases:
        result = run(probe, archive_path, *queries, success=False)
        assert result.returncode == expected, (name, result.returncode)
        exit_codes[name] = result.returncode

    source = work / "bounded-input"
    source.mkdir()
    valid = source / ("valid" + video.suffix)
    valid.write_bytes(video.read_bytes())
    (source / "corrupt.mp4").write_bytes(b"not a video")
    with (source / "oversized.mp4").open("xb") as oversized:
        oversized.truncate(MAX_VIDEO_BYTES + 1)
    bounded = work / "bounded.aiarc"
    run(cli, "pack", source, "--output", bounded)
    response = json.loads(run(probe, bounded, query).stdout)
    coverage = response["coverage"]
    assert (coverage["candidates"], coverage["indexed"], coverage["invalid"], coverage["limited"]) == (3, 1, 1, 1)
    hits = response["queries"][0]["results"]
    assert hits and {hit["path"] for hit in hits} == {valid.name}
    assert coverage["original_bytes_read"] == valid.stat().st_size + (source / "corrupt.mp4").stat().st_size
    return {"exit_codes": exit_codes, "malformed_and_oversized_video_coverage": coverage}


def evaluate(cli, probe, work):
    corpus = work / "corpus"
    run(sys.executable, "-B", GENERATOR, corpus)
    manifest_path = corpus / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    metadata = validate_manifest(corpus, manifest)
    source = corpus / "source"
    archive = work / "videos.aiarc"
    run(cli, "pack", source, "--output", archive)
    archive_sha256 = digest(archive)
    entries = verify_originals(cli, archive, source)
    queries = manifest["queries"]
    query_paths = [corpus / "queries" / row["path"] for row in queries]
    started = time.perf_counter_ns()
    response = json.loads(run(probe, archive, *query_paths).stdout)
    elapsed = (time.perf_counter_ns() - started) / 1e6
    verified_ranges, verified_frames = validate_search(
        cli, archive, source, entries, metadata, queries, response
    )
    rankings = [
        [(hit["path"], hit["actual_ms"]) for hit in row["results"]] for row in response["queries"]
    ]
    scheduled = [
        (path, timestamp)
        for path in sorted(metadata, key=lambda name: entries[name]["id"])
        for timestamp in range(0, metadata[path][0]["duration_ms"], SAMPLE_INTERVAL_MS)
    ]
    baseline = scheduled[:TOP_K]
    timings = sorted(row["query_ms"] for row in response["queries"])
    negatives = negative_checks(cli, probe, work, archive, source / next(iter(metadata)), query_paths[0])
    assert digest(archive) == archive_sha256, "video search modified the original archive"
    return {
        "schema_version": 1,
        "platform": platform.platform(),
        "archive_sha256": archive_sha256,
        "archive_bytes": archive.stat().st_size,
        "cli_sha256": digest(cli),
        "probe_sha256": digest(probe),
        "corpus_manifest_sha256": digest(manifest_path),
        "corpus": manifest,
        "originals_verified": len(entries),
        "result_ranges_verified": verified_ranges,
        "result_timestamps_verified": verified_frames,
        "vision": {
            **quality(queries, rankings, metadata),
            "batch_wall_ms": elapsed,
            "query_median_ms": statistics.median(timings),
            "query_p95_ms": timings[math.ceil(0.95 * len(timings)) - 1],
        },
        "archive_order": {
            **quality(queries, [baseline] * len(queries), metadata),
            "selected_frames": [{"path": path, "actual_ms": timestamp} for path, timestamp in baseline],
        },
        "probe": response,
        "negative_checks": negatives,
    }


def main():
    if not __debug__:
        raise RuntimeError("video-search validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("probe", type=Path)
    parser.add_argument("--json", type=Path, help="write a new JSON receipt")
    args = parser.parse_args()
    cli, probe = (path.resolve(strict=True) for path in (args.cli, args.probe))
    with tempfile.TemporaryDirectory(prefix="aiarc-video-search-") as temporary:
        receipt = evaluate(cli, probe, Path(temporary).resolve())
    text = json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
