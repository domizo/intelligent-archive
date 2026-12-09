"""Profile hot primitive calls on B01–B06 independently of SQLite and disk publication."""

import argparse
import json
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import local

from benchmarks.run import blake3, generate, zstd
from experiments.sqlite_poc import chunks, decode


def profile(root):
    paths = [p for p in sorted(root.rglob("*")) if p.is_file()]
    timed = []
    records = []
    for _ in range(5):
        t = time.perf_counter()
        records = [r for p in paths for r in chunks(p, 65536, "cdc")]
        cdc_s = time.perf_counter() - t  # Includes open, mmap and copying the bytes.
        t = time.perf_counter()
        hashes = [blake3.blake3(r).digest() for r in records]
        hash_s = time.perf_counter() - t
        timed.append({"cdc_s": cdc_s, "blake3_s": hash_s})
    # Keeping one corpus in memory isolates codec throughput. The SQLite pack path uses one chunk at a time.
    unique = list(dict.fromkeys(records))
    if len(set(hashes)) != len(unique):
        raise ValueError("duplicate-digest groups disagree with bytewise groups")
    digest = [blake3.blake3(r).digest() for r in unique]

    def compress(raw):
        if not hasattr(context, "encoder"):
            context.encoder = zstd.ZstdCompressor(level=3)
        compressed = context.encoder.compress(raw)
        return (1, compressed) if len(compressed) < len(raw) else (0, raw)

    trials = []
    for n in (1, 2, 4, 8):
        for trial in range(5):
            context = local()
            t = time.perf_counter()
            cpu = time.process_time()
            if n == 1:
                results = list(map(compress, unique))
            else:
                with ThreadPoolExecutor(n) as pool:
                    results = list(pool.map(compress, unique))
            wall = time.perf_counter() - t
            used = time.process_time() - cpu
            t = time.perf_counter()
            for (codec, stored), raw, h in zip(results, unique, digest):
                if decode(stored, codec, len(raw), h) != raw:
                    raise ValueError("codec round trip failed")
            trials.append(
                dict(
                    workers=n,
                    trial=trial,
                    compress_s=wall,
                    cpu_s=used,
                    decode_verify_s=time.perf_counter() - t,
                    unique_raw=sum(map(len, unique)),
                    stored=sum(len(z) for _, z in results),
                )
            )
    return dict(
        logical=sum(map(len, records)),
        cdc_refs=len(records),
        unique_chunks=len(unique),
        primitive_trials=timed,
        compression_trials=trials,
        compress_median_s={
            n: statistics.median(t["compress_s"] for t in trials if t["workers"] == n)
            for n in (1, 2, 4, 8)
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "source"
        generate(root)
        result = profile(root)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
