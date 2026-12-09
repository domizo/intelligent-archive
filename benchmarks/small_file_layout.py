"""Measure compression and partial-read costs on the fixed Phase 5 small-file corpora."""

import argparse
from collections import OrderedDict
from dataclasses import dataclass
import json
from math import ceil
from pathlib import Path
import platform
from random import Random
from statistics import median
from time import perf_counter_ns

from blake3 import blake3
import zstandard as zstd

from experiments.small_file_corpus import datasets
from experiments.small_file_layout import build


SAMPLE_SEED = 77332
BLOCK_KIB = (4, 16, 64, 256)
DICTIONARY_KIB = (4, 16)
CACHE_KIB = (64, 512)


@dataclass(frozen=True)
class Variant:
    name: str
    layout: str
    block_bytes: int | None = None
    dictionary_kib: int | None = None


def variants():
    return [
        Variant("individual", "individual"),
        *(Variant(f"dictionary-{kib}", "individual", dictionary_kib=kib) for kib in DICTIONARY_KIB),
        *(Variant(f"{layout}-{kib}", layout, block_bytes=kib * 1024)
          for layout in ("path", "suffix", "similarity") for kib in BLOCK_KIB),
    ]


def json_digest(data):
    return blake3(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def describe(values):
    ordered = sorted(values)
    return {"min": ordered[0], "p50": median(ordered),
            "p95": ordered[ceil(len(ordered) * 0.95) - 1], "max": ordered[-1]}


def exact(path, actual, expected):
    if actual != expected:
        raise ValueError(f"round-trip verification failed for {path!r}")


def measured_access(archive, originals, paths):
    observations = {}
    for path in paths:
        result, cold, decoded = archive.read(path)
        same, resident, resident_decoded = archive.read(path, dictionary_loaded=True)
        exact(path, result, originals[path])
        exact(path, same, result)
        if cold - resident not in (0, archive.dictionary_bytes) or resident_decoded != decoded:
            raise ValueError("inconsistent dictionary and read accounting")
        block, offset, length = archive.location(path)
        if block < 0 or length != len(result) or offset < 0 or offset + length > decoded:
            raise ValueError("requested file outside its decoded block")
        observations[path] = (block, length, cold, resident, decoded)
    return observations


def cold_access(observations, dictionary_bytes):
    rows = list(observations.values())
    requested = sum(row[1] for row in rows)

    def cost(column):
        values = [row[column] for row in rows]
        return {"bytes_per_request": describe(values),
                "total_bytes": sum(values),
                "amplification": sum(values) / requested,
                "per_request_amplification": describe([row[column] / row[1] for row in rows])}

    cold = cost(2)
    resident = cost(3)
    dictionary_reads = sum(row[2] != row[3] for row in rows)
    return {"requests": len(rows), "requested_bytes": requested,
            "stored_dictionary_cold": cold, "stored_dictionary_resident": resident,
            "decoded_data": cost(4), "requests_needing_dictionary": dictionary_reads,
            "stored_with_one_dictionary_load": resident["total_bytes"] + (dictionary_bytes if dictionary_reads else 0)}


def cached_access(observations, paths, budget, dictionary_bytes):
    """Replay observed reads with LRU DATA accounting and a separately retained dictionary."""
    blocks = OrderedDict()
    used = hits = stored = decoded = requested = dictionary_cost = 0
    for path in paths:
        block, raw_file_size, cold, resident, raw_block_size = observations[path]
        requested += raw_file_size
        if block in blocks:
            hits += 1
            blocks.move_to_end(block)
            continue
        stored += resident
        decoded += raw_block_size
        if cold != resident:
            dictionary_cost = dictionary_bytes
        if raw_block_size <= budget:
            while used + raw_block_size > budget:
                _, evicted = blocks.popitem(last=False)
                used -= evicted
            blocks[block] = raw_block_size
            used += raw_block_size
    return {"budget_bytes": budget, "requests": len(paths), "hits": hits,
            "misses": len(paths) - hits, "requested_bytes": requested,
            "stored_bytes": stored + dictionary_cost, "dictionary_bytes_loaded": dictionary_cost,
            "decoded_bytes": decoded, "stored_amplification": (stored + dictionary_cost) / requested,
            "decoded_amplification": decoded / requested}


def build_variant(files, variant, dictionaries):
    return build(files, layout=variant.layout, block_size=variant.block_bytes,
                 dictionary=dictionaries.get(variant.dictionary_kib))


def measure(dataset, repeats):
    files = dataset.files
    # Do not train on any nonempty byte sequence that also appears in the test set.
    if not dataset.training or not set(dataset.training).isdisjoint(files.values()):
        raise ValueError("dictionary training and measured file content overlap")
    by_path = sorted(path for path, data in files.items() if data)
    shuffled = by_path.copy()
    Random(SAMPLE_SEED).shuffle(shuffled)
    dictionaries = {}
    training_ms = {}
    for kib in DICTIONARY_KIB:
        elapsed = []
        for _ in range(repeats):
            start = perf_counter_ns()
            trained = zstd.train_dictionary(kib * 1024, dataset.training, threads=0).as_bytes()
            elapsed.append((perf_counter_ns() - start) / 1_000_000)
            if kib in dictionaries and dictionaries[kib] != trained:
                raise ValueError("dictionary training was not deterministic")
            dictionaries[kib] = trained
        training_ms[str(kib)] = elapsed

    configs = variants()
    positions = {variant.name: {"build_ms": [], "scan_verify_ms": [], "shuffled_read_ms": []}
                 for variant in configs}
    runs = {}
    # Untimed warm-up and I/O accounting. Reuse the same corpus and access orders for all variants.
    for variant in configs:
        archive = build_variant(files, variant, dictionaries)
        verified = archive.verify()
        if verified["files"] != len(files) or verified["source_bytes"] != sum(map(len, files.values())):
            raise ValueError("verified counts disagree with the source corpus")
        observations = measured_access(archive, files, shuffled)
        for path in files.keys() - observations.keys():
            if archive.read(path) != (b"", 0, 0):
                raise ValueError("empty file incurred DATA or decompression I/O")
        runs[variant.name] = {**verified, "layout": variant.layout,
                              "block_cap_bytes": variant.block_bytes,
                              "stored_payload_bytes": archive.data_bytes + archive.dictionary_bytes,
                              "cold_read": cold_access(observations, archive.dictionary_bytes),
                              "cache_replay": {str(kib): {
                                  "path_order": cached_access(observations, by_path, kib * 1024, archive.dictionary_bytes),
                                  "shuffled": cached_access(observations, shuffled, kib * 1024, archive.dictionary_bytes),
                              } for kib in CACHE_KIB}}

    # Rotate timing order to distribute warm-up and host load across variants.
    for trial in range(repeats):
        offset = trial % len(configs)
        for variant in configs[offset:] + configs[:offset]:
            elapsed = positions[variant.name]
            start = perf_counter_ns()
            archive = build_variant(files, variant, dictionaries)
            elapsed["build_ms"].append((perf_counter_ns() - start) / 1_000_000)
            start = perf_counter_ns()
            checked = archive.verify()
            elapsed["scan_verify_ms"].append((perf_counter_ns() - start) / 1_000_000)
            if any(value != runs[variant.name][key] for key, value in checked.items()):
                raise ValueError("frame sizes or restoration changed across repeats")
            start = perf_counter_ns()
            for path in shuffled:
                payload, _, _ = archive.read(path, dictionary_loaded=True)
                exact(path, payload, files[path])
            elapsed["shuffled_read_ms"].append((perf_counter_ns() - start) / 1_000_000)
    for variant in configs:
        elapsed = positions[variant.name]
        runs[variant.name]["wall_ms"] = {name: {"trials": values, "summary": describe(values)}
                                        for name, values in elapsed.items()}

    manifest = {path: [len(data), blake3(data).hexdigest()] for path, data in files.items()}
    return {"files": len(files), "empty_files": len(files) - len(by_path),
            "logical_bytes": sum(map(len, files.values())),
            "unique_content_bytes": sum(map(len, set(files.values()))),
            "manifest_blake3": json_digest(manifest),
            "training": {"samples": len(dataset.training), "bytes": sum(map(len, dataset.training)),
                         "samples_blake3": json_digest([blake3(t).hexdigest() for t in dataset.training]),
                         "dictionaries": {str(kib): {"bytes": len(value), "blake3": blake3(value).hexdigest(),
                                                      "training_wall_ms": training_ms[str(kib)]}
                                          for kib, value in dictionaries.items()}},
            "variants": runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new JSON file")
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if not 3 <= args.repeats <= 20:
        parser.error("--repeats must be between 3 and 20")
    report = {"schema_version": 1, "platform": platform.platform(), "python": platform.python_version(),
              "python_zstandard": zstd.__version__, "zstd": zstd.ZSTD_VERSION, "zstd_level": 3,
              "thread_count": 1, "repeats": args.repeats, "shuffle_seed": SAMPLE_SEED,
              "cold_scope": "empty DATA block cache; separately show cold and resident dictionary",
              "timing_scope": "single process, in-memory codec, no archive or filesystem I/O",
              "datasets": {dataset.name: measure(dataset, args.repeats) for dataset in datasets()}}
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
