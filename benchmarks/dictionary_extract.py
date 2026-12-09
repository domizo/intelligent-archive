"""Measure verified whole-archive extraction with and without a Zstandard dictionary."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import stat
import statistics
import subprocess
import tempfile
import time

from blake3 import blake3
import zstandard

from benchmarks.small_file_layout_baseline import run
from experiments.corpus import MTIME, manifest
from experiments.small_file_corpus import datasets


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def file_attributes(root, paths):
    result = {}
    for path in paths:
        info = (root / path).stat()
        result[path] = (stat.S_IMODE(info.st_mode), info.st_mtime_ns)
    return result


def prepare(cli, root, dataset):
    work = root / dataset.name
    source = work / "source"
    source.mkdir(parents=True)
    for name, data in dataset.files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    for path in source.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)
        os.utime(path, (MTIME, MTIME))
    reference = manifest(source)
    expected_dirs = {name for name, data in reference.items() if data is None}
    attributes = file_attributes(source, reference)
    dictionary = work / "training.zdict"
    dictionary.write_bytes(zstandard.train_dictionary(4096, dataset.training, threads=0).as_bytes())
    archive_paths = {method: work / f"{method}.aiarc" for method in ("basic", "dictionary")}
    archives = {}
    for method, archive in archive_paths.items():
        extra = ["--dictionary", dictionary] if method == "dictionary" else []
        run([cli, "pack", source, "--output", archive, "--compression", "balanced", *extra], work)
        run([cli, "verify", archive, "--full"], work)
        inspection = json.loads(run([cli, "inspect", archive, "--json"], work))
        dictionary_chunks = inspection.get("zstd_dictionary_chunks", 0)
        if bool(dictionary_chunks) != (method == "dictionary"):
            raise ValueError(f"{dataset.name}/{method}: unexpected dictionary selection")
        archives[method] = {
            "archive_bytes": inspection["archive_size"],
            "data_bytes": inspection["data_size"],
            "dictionary_chunks": dictionary_chunks,
            "sha256": sha256(archive),
        }
    info = {
        "files": len(dataset.files),
        "directories": len(expected_dirs),
        "logical_bytes": sum(map(len, dataset.files.values())),
        "manifest_blake3": blake3(
            json.dumps(reference, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "training_files": len(dataset.training),
        "trained_dictionary_bytes": dictionary.stat().st_size,
        "trained_dictionary_sha256": sha256(dictionary),
        **archives,
    }
    return info, (work, dataset.files, expected_dirs, attributes, archive_paths)


def extract(cli, prepared, method):
    work, expected_files, expected_dirs, attributes, archives = prepared
    with tempfile.TemporaryDirectory(dir=work, prefix="trial-") as temporary:
        output = Path(temporary) / "restored"
        start = time.perf_counter_ns()
        subprocess.run(
            [cli, "extract", archives[method], "--output", output],
            # Let the CLI enforce its extraction deadline. A Python timeout on
            # POSIX makes wait() poll, biasing these short measurements.
            cwd=work, check=True, stdout=subprocess.DEVNULL,
        )
        elapsed = time.perf_counter_ns() - start
        files, dirs = {}, set()
        for path in output.rglob("*"):
            name = path.relative_to(output).as_posix()
            if path.is_symlink():
                raise ValueError(f"unexpected symlink in {method}: {name}")
            if path.is_file():
                files[name] = path.read_bytes()
            elif path.is_dir():
                dirs.add(name)
            else:
                raise ValueError(f"unexpected entry in {method}: {name}")
        if files != expected_files or dirs != expected_dirs:
            raise ValueError(f"{method}: restored paths or bytes differ")
        if file_attributes(output, attributes) != attributes:
            raise ValueError(f"{method}: restored permissions or mtime differ")
        return elapsed / 1e6


def distribution(values):
    ordered = sorted(values)
    return {
        "runs": len(values),
        "min": ordered[0],
        "median": statistics.median(ordered),
        "p95_nearest_rank": ordered[math.ceil(0.95 * len(ordered)) - 1],
        "max": ordered[-1],
    }


def compare(args):
    started = datetime.now(timezone.utc)
    report = {
        "schema_version": 1,
        "started_utc": started.isoformat(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "filesystem": args.filesystem,
        "python": platform.python_version(),
        "python_zstandard": zstandard.__version__,
        "training_zstd": ".".join(map(str, zstandard.ZSTD_VERSION)),
        "cli_sha256": sha256(args.cli),
        "runner_sha256": sha256(Path(__file__)),
        "operation": "aiarc extract ARCHIVE --output NEW_DIRECTORY",
        "scope": (
            "Wall clock includes CLI startup, archive opening and validation, and complete extraction. "
            "Source generation, dictionary training, packing, warm-ups, content checks and cleanup "
            "are outside the timed runs."
        ),
        "cache_policy": (
            "Warm file cache. The OS page cache was retained, with one untimed warm-up per "
            "dataset, round, and method. Every extraction starts a new process and destination."
        ),
        "verification": "All paths, original bytes, modes and mtimes checked after every extraction",
        "rounds": args.rounds,
        "pairs_per_dataset_per_round": args.pairs,
        "datasets": {},
        "samples": [],
    }
    prepared = {}
    with tempfile.TemporaryDirectory(dir=args.work, prefix="extract-") as temporary:
        work = Path(temporary)
        cli = work / args.cli.name
        shutil.copy2(args.cli, cli)
        if sha256(cli) != report["cli_sha256"]:
            raise ValueError("CLI binary changed during preparation")
        for dataset in datasets():
            report["datasets"][dataset.name], prepared[dataset.name] = prepare(cli, work, dataset)
        for round_id in range(args.rounds):
            order = list(prepared)
            if round_id % 2:
                order.reverse()
            for dataset in order:
                inputs = prepared[dataset]
                for method in ("basic", "dictionary") if round_id % 2 == 0 else ("dictionary", "basic"):
                    extract(cli, inputs, method)
                for pair in range(args.pairs):
                    methods = ["basic", "dictionary"]
                    if (round_id + pair) % 2:
                        methods.reverse()
                    elapsed = {method: extract(cli, inputs, method) for method in methods}
                    report["samples"].append({
                        "dataset": dataset, "round": round_id + 1, "pair": pair + 1,
                        "method_order": methods, "wall_ms": elapsed,
                    })
    for dataset, info in report["datasets"].items():
        rows = [sample["wall_ms"] for sample in report["samples"] if sample["dataset"] == dataset]
        info["wall_ms"] = {
            method: distribution([row[method] for row in rows]) for method in ("basic", "dictionary")
        }
        info["paired_dictionary_over_basic"] = distribution([
            row["dictionary"] / row["basic"] for row in rows
        ])
    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path, help="parent of private trial directories")
    parser.add_argument("--output", required=True, type=Path, help="new JSON report")
    parser.add_argument("--filesystem", required=True, help="verified filesystem at --work")
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--pairs", type=int, default=6)
    args = parser.parse_args()
    if args.rounds < 2 or args.rounds % 2 or args.pairs < 2 or args.pairs % 2:
        parser.error("--rounds and --pairs must be even and at least 2")
    if args.output.exists():
        parser.error("choose a new report path")
    args.cli = args.cli.resolve(strict=True)
    args.work = args.work.resolve()
    args.work.mkdir(parents=True, exist_ok=True)
    report = compare(args)
    with args.output.open("x") as output:
        json.dump(report, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
