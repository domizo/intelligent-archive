"""Vary compression settings, retain measured peers within 10% of Basic balanced."""

import argparse
import hashlib
import json
import random
import tempfile
from pathlib import Path

from benchmarks.run import SEED, generate, group_summary, manifest, run_archive


def compare(aiarc):
    choices = (
        [("zip", n) for n in (1, 6, 9)]
        + [("tar.zst", n) for n in (1, 3, 5, 6, 7, 8, 9, 12, 15, 17, 19)]
        + [("aiarc", "balanced")]
    )
    rows = []
    rng = random.Random(SEED)
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp).resolve()
        source = work / "source"
        generate(source)
        for dataset, path in [("combined", source), ("B04", source / "B04")]:
            expected = manifest(path)
            for trial in range(3):
                rng.shuffle(choices)
                for method, setting in choices:
                    with tempfile.TemporaryDirectory(dir=work) as d:
                        size, times, _, _ = run_archive(
                            method, path, expected, Path(d), aiarc, setting
                        )
                        rows.append(
                            dict(
                                dataset=dataset,
                                method=method,
                                setting=setting,
                                trial=trial,
                                archive_bytes=size,
                                **times["pack"],
                            )
                        )
    summary = group_summary(rows, ["dataset", "method", "setting"])
    for group in summary:
        ref = next(
            s
            for s in summary
            if s["dataset"] == group["dataset"] and s["method"] == "aiarc"
        )
        group["size_relative_to_balanced"] = (
            group["archive_bytes"] / ref["archive_bytes"]
        )
        group["time_relative_to_balanced"] = (
            group["wall_s"]["median"] / ref["wall_s"]["median"]
        )
    return dict(cli_sha256=hashlib.sha256(aiarc.read_bytes()).hexdigest(), trials=rows, summary=summary)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--aiarc", type=lambda s: Path(s).resolve(strict=True), required=True
    )
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    args.output.write_text(json.dumps(compare(args.aiarc), indent=2) + "\n")
