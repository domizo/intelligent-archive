"""Search transcripts of bounded, archived PCM audio with a local Whisper model."""

import argparse
from contextlib import closing
from hashlib import sha256
from importlib.metadata import version
import io
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct
import sys
import time
import wave


SAMPLE_RATE = 16_000
MAX_DURATION_SECONDS = 60
MAX_AUDIO_BYTES = 4 << 20
MAX_INDEX_BYTES = 32 << 20
MAX_CANDIDATES = 16
MAX_ARCHIVE_BYTES = 256 << 20
MAX_ENTRIES = 8192
PAGE_SIZE = 256
MAX_SPEECH_WINDOWS = 32
MAX_SEGMENTS_PER_AUDIO = 128
MAX_SEGMENT_BYTES = 4096
MAX_QUERIES = 32
TOP_K = 5
MIN_SILENCE_MS = 2000
SPEECH_PADDING_MS = 400
QUERY_WORDS = re.compile(r"[a-z0-9]+", re.IGNORECASE | re.ASCII)


class InvalidAudio(ValueError):
    """The original cannot be passed to the bounded PCM transcription path."""


class AudioLimit(ValueError):
    """A valid PCM input is larger than the per-audio processing budget."""


def elapsed_ms(start):
    return (time.monotonic() - start) * 1000


def check_time(deadline):
    if time.monotonic() >= deadline:
        raise ValueError("audio-search trial exceeded its processing budget")


def match_expression(query):
    if len(query.encode()) > 512:
        raise ValueError("audio search text exceeds 512 UTF-8 bytes")
    words = list(dict.fromkeys(QUERY_WORDS.findall(query.lower())))
    if not words or len(words) > 32:
        raise ValueError("provide one to 32 English words per query")
    # Tokens are restricted to ASCII letters/digits. Quoting and binding
    # make all user input literal in both the FTS and SQL parsers.
    return " AND ".join(f'"{word}"' for word in words)


def decode_pcm(data):
    if (len(data) < 12 or len(data) > MAX_AUDIO_BYTES or data[:4] != b"RIFF"
            or data[8:12] != b"WAVE" or struct.unpack_from("<I", data, 4)[0] + 8 != len(data)):
        raise InvalidAudio("expected a complete RIFF/WAVE file")
    try:
        with wave.open(io.BytesIO(data), "rb") as source:
            if (source.getcomptype(), source.getnchannels(), source.getsampwidth(),
                    source.getframerate()) != ("NONE", 1, 2, SAMPLE_RATE):
                raise InvalidAudio("expected 16 kHz, 16-bit, mono PCM")
            frames = source.getnframes()
            if frames < 1:
                raise InvalidAudio("empty audio")
            if frames > SAMPLE_RATE * MAX_DURATION_SECONDS:
                raise AudioLimit("audio exceeds 60 seconds")
            pcm = source.readframes(frames + 1)
    except (EOFError, wave.Error) as error:
        raise InvalidAudio("invalid PCM wave header") from error
    if len(pcm) != frames * 2:
        raise InvalidAudio("truncated or misaligned PCM samples")
    duration_ms = (frames * 1000 + SAMPLE_RATE - 1) // SAMPLE_RATE
    return pcm, duration_ms


def hash_file(path):
    checksum = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def load_model(directory):
    model_path = directory.resolve(strict=True)
    # Certain faster-whisper versions attempt to retrieve a tokenizer even
    # with local_files_only if it is absent from an existing local directory.
    required = ("config.json", "tokenizer.json", "model.bin")
    vocabulary = tuple(name for name in ("vocabulary.json", "vocabulary.txt")
                       if (model_path / name).is_file())
    if not model_path.is_dir() or not vocabulary or not all(
        (model_path / name).is_file() for name in required
    ):
        raise ValueError("provide a complete local CTranslate2 model directory")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from faster_whisper import WhisperModel
    from faster_whisper.utils import get_assets_path

    asset_names = required + vocabulary
    if (model_path / "preprocessor_config.json").is_file():
        asset_names += ("preprocessor_config.json",)
    assets = {name: hash_file(model_path / name) for name in asset_names}
    vad_path = Path(get_assets_path())
    vad_assets = {
        name: hash_file(vad_path / name)
        for name in ("silero_encoder_v5.onnx", "silero_decoder_v5.onnx")
    }
    receipt = {
        "provider": "faster-whisper",
        "runtime_version": version("faster-whisper"),
        "ctranslate2_version": version("ctranslate2"),
        "model_sha256": assets["model.bin"],
        "assets_sha256": assets,
        "language": "en",
        "compute_type": "int8",
        "voice_activity": {
            "provider": "silero-v5",
            "assets_sha256": vad_assets,
            "min_silence_ms": MIN_SILENCE_MS,
            "speech_padding_ms": SPEECH_PADDING_MS,
        },
    }
    model = WhisperModel(str(model_path), device="cpu", compute_type="int8",
                         cpu_threads=2, num_workers=1, local_files_only=True)
    return model, receipt


def archive_entries(archive, deadline):
    after = None
    count = 0
    while True:
        check_time(deadline)
        page = archive.list(after=after, limit=PAGE_SIZE)
        count += len(page["entries"])
        if count > MAX_ENTRIES:
            raise ValueError("audio-search trial exceeds the archive entry budget")
        yield from page["entries"]
        after = page["next_cursor"]
        if after is None:
            return


def transcribe(model, data, duration_ms, entry, deadline):
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    samples = np.frombuffer(data, dtype="<i2").astype(np.float32)
    samples *= 1.0 / 32768
    windows = get_speech_timestamps(
        samples,
        VadOptions(min_silence_duration_ms=MIN_SILENCE_MS, speech_pad_ms=SPEECH_PADDING_MS,
                   max_speech_duration_s=MAX_DURATION_SECONDS),
        sampling_rate=SAMPLE_RATE,
    )
    if len(windows) > MAX_SPEECH_WINDOWS:
        raise ValueError("voice activity results exceed the per-audio window budget")
    original = {
        "file_id": entry["id"],
        "path": entry["path"],
        "source_digest": entry["content_digest"],
        "locator": {"type": "byte_range", "start": 0, "end": entry["size"]},
    }
    segments = []
    previous_end = generated = 0
    for window in windows:
        check_time(deadline)
        first, last = window["start"], window["end"]
        if (type(first) is not int or type(last) is not int
                or not previous_end <= first < last <= len(samples)):
            raise ValueError("voice activity detector produced an invalid sample range")
        previous_end = last
        window_duration = (last - first) / SAMPLE_RATE
        origin_ms = first * 1000 / SAMPLE_RATE
        window_end_ms = min(duration_ms, (last * 1000 + SAMPLE_RATE - 1) // SAMPLE_RATE)
        # Recognize each speech interval independently, then translate all
        # recognizer timestamps back into the untouched original's timeline.
        results, _ = model.transcribe(
            samples[first:last], language="en", task="transcribe", beam_size=1, temperature=0.0,
            condition_on_previous_text=False, vad_filter=False,
        )
        for result in results:
            check_time(deadline)
            generated += 1
            if generated > MAX_SEGMENTS_PER_AUDIO:
                raise ValueError("generated transcript exceeds the segment budget")
            if not all(math.isfinite(t) for t in (result.start, result.end)):
                raise ValueError("recognizer produced a non-finite timestamp")
            if result.start < 0 or result.end < result.start:
                raise ValueError("recognizer produced an invalid time range")
            if result.start >= window_duration:
                continue
            start = math.floor(origin_ms + result.start * 1000)
            end = min(window_end_ms, math.ceil(origin_ms + min(result.end, window_duration) * 1000))
            text = result.text.strip()
            if len(text.encode()) > MAX_SEGMENT_BYTES:
                raise ValueError("generated transcript segment exceeds the byte budget")
            if text and end > start:
                segments.append({**original, "start_ms": start, "end_ms": end, "text": text})
    check_time(deadline)
    return segments


def build_transcript(archive, model, deadline):
    coverage = dict(candidates=0, indexed=0, invalid=0, limited=0, untranscribed=0,
                    original_bytes_read=0, segments=0)
    segments = []
    for entry in archive_entries(archive, deadline):
        if entry["kind"] != "file" or not entry["path"].lower().endswith(".wav"):
            continue
        coverage["candidates"] += 1
        size = entry["size"]
        if (coverage["candidates"] > MAX_CANDIDATES or size > MAX_AUDIO_BYTES
                or size > MAX_INDEX_BYTES - coverage["original_bytes_read"]):
            coverage["limited"] += 1
            continue
        check_time(deadline)
        data = archive.read(entry["path"])
        coverage["original_bytes_read"] += len(data)
        try:
            pcm, duration_ms = decode_pcm(data)
        except AudioLimit:
            coverage["limited"] += 1
            continue
        except InvalidAudio:
            coverage["invalid"] += 1
            continue
        recognized = transcribe(model, pcm, duration_ms, entry, deadline)
        if recognized:
            coverage["indexed"] += 1
            segments.extend(recognized)
        else:
            coverage["untranscribed"] += 1
    coverage["segments"] = len(segments)
    return coverage, segments


def search(database, segments, query, expression):
    start = time.monotonic()
    hits = database.execute(
        """SELECT rowid, bm25(transcript) AS score
           FROM transcript WHERE transcript MATCH ?
           ORDER BY score, rowid LIMIT ?""",
        (expression, TOP_K),
    )
    results = [{**segments[row_id - 1], "score": score} for row_id, score in hits]
    return {"query": query, "route": "fts5_unicode61", "query_ms": elapsed_ms(start),
            "results": results}


def run(archive_path, model_dir, queries):
    expressions = [match_expression(query) for query in queries]
    info = archive_path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("expected a regular archive of at most 256 MiB")

    import intelligent_archive as ia

    start = time.monotonic()
    deadline = start + 120
    with (ia.open(archive_path) as archive, closing(sqlite3.connect(":memory:")) as database):
        database.execute("CREATE VIRTUAL TABLE transcript USING fts5(text, tokenize='unicode61')")
        model, model_receipt = load_model(model_dir)
        coverage, segments = build_transcript(archive, model, deadline)
        ordered = sorted(segments, key=lambda row: (row["file_id"], row["start_ms"], row["end_ms"]))
        database.executemany("INSERT INTO transcript(rowid, text) VALUES (?, ?)",
                             ((i, segment["text"]) for i, segment in enumerate(ordered, 1)))
        index_ms = elapsed_ms(start)
        result = [search(database, ordered, query, expression)
                  for query, expression in zip(queries, expressions, strict=True)]
        archive.verify()
        check_time(deadline)
    return {
        "schema_version": 1, "model": model_receipt, "coverage": coverage, "index_ms": index_ms,
        "segments": ordered, "queries": result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("queries", nargs="+")
    args = parser.parse_intermixed_args()
    if len(args.queries) > MAX_QUERIES:
        parser.error("provide no more than 32 queries")
    try:
        response = run(args.archive, args.model_dir, args.queries)
        print(json.dumps(response, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError, ImportError, RuntimeError, sqlite3.Error) as error:
        print(f"audio-search: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
