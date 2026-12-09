"""Compare offline extract commands with a fixed corpus and balanced order within each round."""
import argparse
import datetime
import json
import platform
import shutil
import tempfile
from pathlib import Path

from benchmarks.run import group_summary
from benchmarks.small_file_extract import measure_dataset, sha256
from experiments.corpus import SEED, generate


def run(args, methods):
    reference = json.loads(Path("benchmarks/results/p1.json").read_text())["datasets"]
    report = {
        "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "filesystem": args.filesystem,
        "seed": SEED,
        "runner_sha256": sha256(Path(__file__)),
        "measurement_module_sha256": sha256(Path(measure_dataset.__code__.co_filename)),
        "binaries": {name: {"name": exe.name, "sha256": sha256(exe)} for name, exe in methods.items()},
        "methodology": (
            "Fresh temporary destinations on one filesystem, warm OS cache, one warm-up excluded "
            "per dataset/method/round. Trial order rotates one position each repetition, with the "
            "base order reversed on alternate rounds. Every output is checked outside timing "
            "against the source paths, sizes and BLAKE3; AIARC also checks mtime and permissions."
        ),
        "rounds": args.rounds,
        "repeats_per_round": args.repeats,
        "datasets": {},
        "base_order_by_round": [],
        "samples": [],
    }
    with tempfile.TemporaryDirectory(dir=args.work.resolve()) as stage:
        corpus = Path(stage) / "input"
        generate(corpus)
        for round_id in range(args.rounds):
            work = Path(stage) / f"round-{round_id + 1}"
            work.mkdir()
            order = list(methods)
            if round_id % 2:
                order.reverse()
            start = (round_id // 2) % len(order)
            order = order[start:] + order[:start]
            report["base_order_by_round"].append(order)
            round_methods = {name: methods[name] for name in order}
            for dataset in args.datasets:
                source = corpus if dataset == "combined" else corpus / dataset
                archives, samples = measure_dataset(
                    work, dataset, source, round_methods, reference[dataset], args.repeats
                )
                if archives != report["datasets"].setdefault(dataset, archives):
                    raise ValueError(f"{dataset}: archive bytes changed across rounds")
                for sample in samples:
                    sample["round"] = round_id + 1
                report["samples"].extend(samples)
                rows = group_summary(samples, ["method"])
                print(f"Round {round_id + 1} {dataset} (ms)",
                      {row["method"]: round(1000 * row["wall_s"]["median"], 2) for row in rows}, flush=True)
    report["summary"] = group_summary(report["samples"], ["dataset", "method"])
    report["round_summaries"] = group_summary(report["samples"], ["round", "dataset", "method"])
    report["finished_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", action="append", required=True, metavar="NAME=CLI")
    parser.add_argument("--datasets", nargs="+", choices=["B01", "B02", "combined"], default=["combined"])
    parser.add_argument("--work", type=Path, required=True, help="parent of the private temporary directory")
    parser.add_argument("--filesystem", required=True, help="verified filesystem type under --work")
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--repeats", type=int, help="runs per method per round; default is the method count")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    methods = {"before": args.baseline.resolve(strict=True)}
    for candidate in args.candidate:
        name, sep, executable = candidate.partition("=")
        if not name or not sep or not executable or name in methods or name == "zip":
            parser.error("each candidate needs a distinct NAME=CLI; before and zip are reserved")
        methods[name] = Path(executable).resolve(strict=True)
    unzip = shutil.which("unzip")
    if not unzip or not shutil.which("zip"):
        parser.error("Info-ZIP zip and unzip must be available")
    methods["zip"] = Path(unzip)
    args.repeats = len(methods) if args.repeats is None else args.repeats
    if args.rounds < 1 or args.repeats < 1 or args.repeats % len(methods):
        parser.error("round count must be positive; repeats must be a positive multiple of the method count")
    if args.output.exists() or len(args.datasets) != len(set(args.datasets)):
        parser.error("choose a new output and list each dataset once")
    args.work.mkdir(parents=True, exist_ok=True)
    report = run(args, methods)
    with args.output.open("x") as output:
        output.write(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
