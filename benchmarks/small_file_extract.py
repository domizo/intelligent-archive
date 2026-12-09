"""Measure complete restorations of the project's synthetic B01, combined and B02 datasets."""
import argparse
import datetime
import hashlib
import json
import platform
import shutil
import stat
import tempfile
from pathlib import Path

from benchmarks.run import command, group_summary, manifest_summary
from experiments.corpus import SEED, generate, manifest


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def attributes(base, entries):
    result = {}
    for name in entries:
        info = (base / name).stat()
        result[name] = (info.st_mtime_ns, stat.S_IMODE(info.st_mode))
    return result


def measure_dataset(work, dataset, source, methods, expected_fingerprint, repeats):
    expected = manifest(source)
    metadata = attributes(source, expected)
    fingerprint = manifest_summary(expected)
    if fingerprint != expected_fingerprint:
        raise ValueError(f"{dataset}: generated corpus differs from Phase 1 reference")
    archive = work / (dataset + ".aiarc")
    zipped = work / (dataset + ".zip")
    command([methods["before"], "pack", source, "--output", archive, "--compression", "balanced"], work)
    command(["zip", "-q", "-X", "-r", zipped, "."], source)
    archives = {
        **fingerprint,
        "aiarc_bytes": archive.stat().st_size,
        "aiarc_sha256": sha256(archive),
        "zip_bytes": zipped.stat().st_size,
        "zip_sha256": sha256(zipped),
    }
    samples = []
    order = list(methods)
    for trial in range(-1, repeats):
        rotation = max(0, trial) % len(order)
        for name in order[rotation:] + order[:rotation]:
            with tempfile.TemporaryDirectory(dir=work) as trial_dir:
                dest = Path(trial_dir) / "restored"
                if name == "zip":
                    argv = [methods[name], "-qq", zipped, "-d", dest]
                    size = archives["zip_bytes"]
                else:
                    argv = [methods[name], "extract", archive, "--output", dest]
                    size = archives["aiarc_bytes"]
                values = command(argv, work)
                if manifest(dest) != expected:
                    raise ValueError(f"{dataset}/{name}: restoration differs from source")
                if name != "zip" and attributes(dest, expected) != metadata:
                    raise ValueError(f"{dataset}/{name}: permissions or mtime differ")
                if trial >= 0:
                    samples.append(dict(dataset=dataset, method=name, trial=trial + 1,
                                        archive_bytes=size, **values))
    return archives, samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True, help="parent of a private temporary directory")
    parser.add_argument("--old", type=Path, required=True, help="previous release CLI")
    parser.add_argument("--new", type=Path, help="candidate release CLI")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--filesystem", required=True, help="verified filesystem type of --work")
    parser.add_argument("--repeats", type=int, default=6)
    args = parser.parse_args()
    if args.output.exists() or args.repeats < 1:
        parser.error("choose a new report path and a positive repeat count")
    unzip = shutil.which("unzip")
    if not unzip or not shutil.which("zip"):
        parser.error("Info-ZIP zip and unzip must be available")
    methods = {"before": args.old.resolve(strict=True)}
    if args.new:
        methods["after"] = args.new.resolve(strict=True)
    methods["zip"] = Path(unzip)
    reference = json.loads(Path("benchmarks/results/p1.json").read_text())["datasets"]
    report = {
        "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "host": platform.platform(),
        "architecture": platform.machine(),
        "filesystem": args.filesystem,
        "seed": SEED,
        "measurement_sha256": sha256(Path(__file__)),
        "cache": "OS cache retained, one warm-up excluded per dataset and method",
        "python": platform.python_version(),
        "binaries": {k: {"name": v.name, "sha256": sha256(v)} for k, v in methods.items()},
        "repeats": args.repeats,
        "datasets": {},
        "samples": [],
        "verification": "All paths, sizes and BLAKE3 after each run; mode and mtime also checked for AIARC",
        "timing": "benchmarks.run.command; fresh destination for every run; method order rotates",
    }
    args.work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.work.resolve()) as stage:
        work = Path(stage)
        corpus = work / "corpus"
        generate(corpus)
        for dataset in ("B01", "combined", "B02"):
            source = corpus if dataset == "combined" else corpus / dataset
            archives, samples = measure_dataset(work, dataset, source, methods, reference[dataset], args.repeats)
            report["datasets"][dataset] = archives
            report["samples"].extend(samples)
            timing = group_summary(samples, ["method"])
            print(dataset, {r["method"]: round(r["wall_s"]["median"] * 1000, 2) for r in timing}, flush=True)
    report["summary"] = group_summary(report["samples"], ["dataset", "method"])
    with args.output.open("x") as f:
        f.write(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
