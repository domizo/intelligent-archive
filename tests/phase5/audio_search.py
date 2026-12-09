"""Verify and measure local speech search on a synthetic PCM archive."""

import argparse
import json
import math
from pathlib import Path
import platform
import re
import statistics
import sys
import tempfile
import time
import wave

from image_search import ROOT, TOP_K, digest, nonnegative_number, run, verify_originals


GENERATOR = ROOT / "experiments/audio_search_corpus.py"
PROBE = ROOT / "experiments/audio_search.py"
SAMPLE_RATE = 16_000
MAX_WAV_BYTES = 4 << 20
MAX_DURATION_SECONDS = 60
OOV_QUERY = "unfindableqqqxz"
LITERAL_QUERY = '"volcano" OR unfindableqqqxz'


def validate_manifest(source, manifest):
    assert manifest["schema_version"] == 1
    files = manifest["files"]
    metadata = {}
    expected = []
    for audio in files:
        name = audio["path"]
        assert Path(name).name == name and name.lower().endswith(".wav") and name not in metadata
        physical = source / name
        assert physical.is_file() and not physical.is_symlink()
        assert digest(physical) == audio["sha256"], name
        with wave.open(str(physical), "rb") as stream:
            assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate(),
                    stream.getcomptype()) == (1, 2, SAMPLE_RATE, "NONE"), name
            frames = stream.getnframes()
            assert 0 < frames <= SAMPLE_RATE * MAX_DURATION_SECONDS
            pcm = stream.readframes(frames)
            assert len(pcm) == frames * 2, name
        duration_ms = audio["duration_ms"]
        assert type(duration_ms) is int and abs(duration_ms * SAMPLE_RATE - frames * 1000) <= SAMPLE_RATE
        previous_end = 0
        previous_frame = 0
        for utterance in audio["utterances"]:
            start, end = utterance["start_ms"], utterance["end_ms"]
            assert type(start) is type(end) is int
            assert previous_end <= start < end <= duration_ms, (name, utterance)
            first_frame, last_frame = utterance["start_sample"], utterance["end_sample"]
            assert type(first_frame) is type(last_frame) is int
            assert previous_frame < first_frame < last_frame < frames, (name, utterance)
            assert start == first_frame * 1000 // SAMPLE_RATE
            assert end == (last_frame * 1000 + SAMPLE_RATE - 1) // SAMPLE_RATE
            assert not any(pcm[previous_frame * 2:first_frame * 2]), (name, utterance)
            assert utterance["query"].strip() and utterance["text"].strip()
            expected.append({"path": name, **utterance})
            previous_end = end
            previous_frame = last_frame
        assert not any(pcm[previous_frame * 2:]), name
        metadata[name] = audio
    assert len(files) == 3 and len(expected) == len({row["query"] for row in expected}) == 6
    names = set(metadata)
    for control in manifest.get("non_audio", []):
        name = control["path"]
        assert Path(name).name == name and name not in names
        physical = source / name
        assert physical.is_file() and not physical.is_symlink() and digest(physical) == control["sha256"]
        names.add(name)
    assert {entry.name for entry in source.iterdir()} == names
    return metadata, expected


def invoke(probe, archive, model_dir, *queries, success=True):
    return run(sys.executable, "-B", probe, archive, "--model-dir", model_dir, *queries, success=success)


def validate_segment(segment, entries, metadata):
    path = segment["path"]
    entry = entries[path]
    assert (segment["file_id"], segment["source_digest"]) == (entry["id"], entry["content_digest"])
    assert segment["locator"] == {"type": "byte_range", "start": 0, "end": entry["size"]}
    start, end = segment["start_ms"], segment["end_ms"]
    assert type(start) is type(end) is int and 0 <= start < end <= metadata[path]["duration_ms"]
    assert isinstance(segment["text"], str) and segment["text"].strip()
    return entry["id"], start, end, segment["text"]


def validate_response(cli, archive, source, entries, metadata, queries, response):
    assert response["schema_version"] == 1
    model = response["model"]
    assert (model["provider"], model["language"], model["compute_type"]) == ("faster-whisper", "en", "int8")
    assert re.fullmatch("[0-9a-f]{64}", model["model_sha256"])
    coverage = response["coverage"]
    assert coverage["candidates"] == len(metadata)
    assert coverage["indexed"] + coverage["untranscribed"] == len(metadata)
    assert coverage["invalid"] == coverage["limited"] == 0
    assert coverage["original_bytes_read"] == sum(entries[path]["size"] for path in metadata)
    segments = response["segments"]
    assert coverage["segments"] == len(segments)
    original_segments = {validate_segment(segment, entries, metadata) for segment in segments}
    rows = response["queries"]
    assert [row["query"] for row in rows] == queries
    verified = set()
    for row in rows:
        assert row["route"] == "fts5_unicode61" and nonnegative_number(row["query_ms"])
        assert len(row["results"]) <= TOP_K
        ranking = []
        for hit in row["results"]:
            identifier, start, end, text = validate_segment(hit, entries, metadata)
            assert (identifier, start, end, text) in original_segments, hit
            assert type(hit["score"]) in (int, float) and math.isfinite(hit["score"]), hit
            ranking.append((hit["score"], identifier, start))
            path = hit["path"]
            if path not in verified:
                locator = hit["locator"]
                returned = run(cli, "read", archive, "--path", path,
                               "--offset", str(locator["start"]),
                               "--length", str(locator["end"] - locator["start"])).stdout
                assert returned == (source / path).read_bytes(), path
                verified.add(path)
        assert ranking == sorted(ranking), row
    assert [row["query"] for row in rows[-2:]] == [OOV_QUERY, LITERAL_QUERY]
    assert all(row["results"] == [] for row in rows[-2:])
    return sorted(verified)


def score_queries(expected, rows):
    scores = {"queries": len(expected), "top_1": 0, "top_3": 0, "queries_with_hits": 0,
              "top_1_center_in_interval": 0}
    for truth, row in zip(expected, rows, strict=True):
        hits = row["results"]
        overlaps = [
            hit["path"] == truth["path"]
            and max(hit["start_ms"], truth["start_ms"]) < min(hit["end_ms"], truth["end_ms"])
            for hit in hits[:3]
        ]
        scores["queries_with_hits"] += bool(hits)
        scores["top_1"] += bool(overlaps and overlaps[0])
        scores["top_3"] += any(overlaps)
        if overlaps and overlaps[0]:
            midpoint_twice = hits[0]["start_ms"] + hits[0]["end_ms"]
            scores["top_1_center_in_interval"] += (
                2 * truth["start_ms"] <= midpoint_twice < 2 * truth["end_ms"]
            )
    return scores


def token_edit_distance(reference, transcript):
    previous = list(range(len(transcript) + 1))
    for index, term in enumerate(reference, 1):
        current = [index]
        for column, candidate in enumerate(transcript, 1):
            current.append(min(current[-1] + 1, previous[column] + 1,
                               previous[column - 1] + (term != candidate)))
        previous = current
    return previous[-1]


def transcript_quality(metadata, segments):
    total_reference = total_edits = 0
    per_file = []
    for path, audio in sorted(metadata.items()):
        source = " ".join(utterance["text"] for utterance in audio["utterances"])
        captured = " ".join(segment["text"] for segment in sorted(
            (row for row in segments if row["path"] == path),
            key=lambda row: (row["start_ms"], row["end_ms"]),
        ))
        reference, transcript = (re.findall(r"[a-z0-9]+", text.lower()) for text in (source, captured))
        edits = token_edit_distance(reference, transcript)
        total_reference += len(reference)
        total_edits += edits
        per_file.append({"path": path, "reference_words": len(reference),
                         "transcript_words": len(transcript), "edit_count": edits})
    return {"reference_words": total_reference, "edit_count": total_edits,
            "word_error_rate": total_edits / total_reference, "files": per_file}


def negative_checks(cli, probe, archive, model_dir, sample, query, work):
    malformed = work / "malformed.aiarc"
    malformed.write_bytes(b"not an archive")
    truncated = work / "truncated.aiarc"
    truncated.write_bytes(archive.read_bytes()[:-1])
    incomplete_model = work / "incomplete-model"
    incomplete_model.mkdir()
    for name in ("config.json", "model.bin", "vocabulary.json"):
        (incomplete_model / name).touch()
    cases = {
        "invalid_archive": (malformed, model_dir, [query]),
        "truncated_archive": (truncated, model_dir, [query]),
        "blank_query": (archive, model_dir, ["  "]),
        "syntax_only_query": (archive, model_dir, ['"(*)']),
        "overlong_query": (archive, model_dir, ["x" * 513]),
        "too_many_queries": (archive, model_dir, [query] * 33),
        "missing_model": (archive, work / "absent-model", [query]),
        "missing_tokenizer": (archive, incomplete_model, [query]),
    }
    exits = {
        name: invoke(probe, candidate, selected_model, *queries, success=False).returncode
        for name, (candidate, selected_model, queries) in cases.items()
    }

    source = work / "bounded-input"
    source.mkdir()
    valid = source / "valid.wav"
    valid.write_bytes(sample.read_bytes())
    malformed_audio = source / "corrupt.wav"
    malformed_audio.write_bytes(b"not PCM")
    with (source / "oversized.wav").open("xb") as oversized:
        oversized.truncate(MAX_WAV_BYTES + 1)
    with wave.open(str(source / "overlong.wav"), "wb") as overlong:
        overlong.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        overlong.writeframes(bytes(2 * SAMPLE_RATE * (MAX_DURATION_SECONDS + 1)))
    with wave.open(str(source / "silence.wav"), "wb") as silence:
        silence.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        silence.writeframes(bytes(2 * SAMPLE_RATE * 2))
    bounded = work / "bounded.aiarc"
    run(cli, "pack", source, "--output", bounded)
    response = json.loads(invoke(probe, bounded, model_dir, query).stdout)
    coverage = response["coverage"]
    assert (coverage["candidates"], coverage["indexed"], coverage["invalid"],
            coverage["limited"], coverage["untranscribed"]) == (5, 1, 1, 2, 1)
    hits = response["queries"][0]["results"]
    assert all(hit["path"] == valid.name for hit in hits)
    return {"exit_codes": exits, "malformed_and_oversized_audio_coverage": coverage}


def evaluate(cli, probe, model_dir, work):
    corpus = work / "corpus"
    run(sys.executable, "-B", GENERATOR, corpus)
    manifest_path = corpus / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    source = corpus / "source"
    metadata, expected = validate_manifest(source, manifest)
    archive = work / "audio.aiarc"
    run(cli, "pack", source, "--output", archive)
    archive_sha256 = digest(archive)
    entries = verify_originals(cli, archive, source)
    queries = [row["query"] for row in expected] + [OOV_QUERY, LITERAL_QUERY]
    start = time.perf_counter_ns()
    response = json.loads(invoke(probe, archive, model_dir, *queries).stdout)
    elapsed = (time.perf_counter_ns() - start) / 1e6
    verified = validate_response(cli, archive, source, entries, metadata, queries, response)
    rows = response["queries"][:len(expected)]
    timings = sorted(row["query_ms"] for row in rows)
    negatives = negative_checks(cli, probe, archive, model_dir,
                                source / expected[0]["path"], queries[0], work)
    assert digest(archive) == archive_sha256, "audio search modified the original archive"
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
        "result_ranges_verified": verified,
        "search": {
            **score_queries(expected, rows),
            "batch_wall_ms": elapsed,
            "query_median_ms": statistics.median(timings),
            "query_p95_ms": timings[math.ceil(0.95 * len(timings)) - 1],
        },
        "transcript_quality": transcript_quality(metadata, response["segments"]),
        "probe": response,
        "negative_checks": negatives,
    }


def main():
    if not __debug__:
        raise RuntimeError("audio-search validation requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("model_dir", type=Path)
    parser.add_argument("--probe", type=Path, default=PROBE)
    parser.add_argument("--json", type=Path, help="write a new JSON receipt")
    args = parser.parse_args()
    cli, probe, model_dir = (path.resolve(strict=True) for path in (args.cli, args.probe, args.model_dir))
    with tempfile.TemporaryDirectory(prefix="aiarc-audio-search-") as temporary:
        receipt = evaluate(cli, probe, model_dir, Path(temporary).resolve())
    text = json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
