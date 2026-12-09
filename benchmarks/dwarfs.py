"""Measure the standalone DwarFS tools against the same synthetic corpus as Basic."""
import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

from benchmarks.run import SEED, command, generate, group_summary, manifest, manifest_summary


def measure(bin_dir):
    binaries = {}
    for name in ("mkdwarfs", "dwarfsck", "dwarfsextract"):
        path = bin_dir / name if bin_dir else shutil.which(name)
        if not path:
            raise SystemExit(f"missing DwarFS executable: {name}")
        binaries[name] = Path(path).resolve(strict=True)
    help_text = subprocess.check_output([binaries["mkdwarfs"], "-h"], text=True)
    result = {
        "version": next(line for line in help_text.splitlines() if line.startswith("mkdwarfs (")),
        "binaries_sha256": {k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in binaries.items()},
        "os": platform.platform(),
        "cpu": platform.machine(),
        "seed": SEED,
        "repeats": 5,
        "datasets": {},
        "trials": [],
    }
    rows = result["trials"]
    with tempfile.TemporaryDirectory(prefix="aiarc-dwarfs-") as tmp:
        work = Path(tmp).resolve()
        source = work / "source"
        generate(source)
        for group, src in [("combined", source)] + [(p.name, p) for p in sorted(source.iterdir())]:
            expected = manifest(src)
            result["datasets"][group] = manifest_summary(expected)
            for trial in range(5):
                with tempfile.TemporaryDirectory(dir=work) as folder:
                    run = Path(folder)
                    archive = run / "sample.dwarfs"
                    dest = run / "restored"
                    dest.mkdir()
                    operations = {
                        "pack": [binaries["mkdwarfs"], "-i", src, "-o", archive, "-l", "7", "-N", "1",
                                 "--no-history", "--log-level", "error"],
                        "list": [binaries["dwarfsck"], "-i", archive, "-l", "-n", "1"],
                        "verify": [binaries["dwarfsck"], "-i", archive, "--check-integrity", "-q", "-n", "1"],
                        "extract": [binaries["dwarfsextract"], "-i", archive, "-o", dest, "-n", "1",
                                    "--log-level", "error"],
                    }
                    for op, args in operations.items():
                        timing = command(args, run)
                        rows.append(dict(dataset=group, method="dwarfs", operation=op, trial=trial,
                                         archive_bytes=archive.stat().st_size, **timing))
                    if manifest(dest) != expected:
                        raise ValueError(f"DwarFS restored corpus differs: {group}, trial {trial}")
    result["summary"] = group_summary(rows, ["dataset", "method", "operation"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, help="directory containing the three DwarFS tools")
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    options.output.write_text(json.dumps(measure(options.bin_dir), indent=2) + "\n")
