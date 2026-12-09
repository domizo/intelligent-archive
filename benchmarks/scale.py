"""B07 local scale gate. Creates and cleans a private temporary corpus and restore tree."""

import argparse
import hashlib
import json
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

from benchmarks.run import command, manifest, manifest_summary


def check(aiarc, output):
    logical = 100_000_000_000
    result = {
        "dataset": "B07",
        "regular_files": 100_000,
        "logical_bytes": logical,
        "trials": 1,
        "description": "99,999 empty files in 100 directories plus one sparse source of zero bytes",
        "seed": 77331,
        "filesystem_cold_cache": False,
        "operations": {},
    }
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        if shutil.disk_usage(base).free < logical + 8_000_000_000:
            raise RuntimeError(
                "at least 108 GB of temporary free space required for a full restore"
            )
        pinned_cli = base / "aiarc"
        shutil.copy2(aiarc, pinned_cli)
        aiarc = pinned_cli
        result["cli_sha256"] = hashlib.sha256(pinned_cli.read_bytes()).hexdigest()
        src = base / "source"
        src.mkdir()
        for i in range(100):
            group = src / f"group{i:03}"
            group.mkdir()
            for j in range(1000 if i < 99 else 999):
                (group / f"{j:03}").touch(exist_ok=False)
        bulk = src / "zero.bin"
        with bulk.open("xb") as f:
            f.truncate(logical)
        arc = base / "scale.aiarc"
        dest = base / "restore"
        print("B07: source created", flush=True)
        expected = manifest(src)
        result["source"] = manifest_summary(expected)
        if result["source"]["logical"] != logical or result["source"]["files"] != 100_000:
            raise ValueError("generated B07 corpus dimensions differ")
        for operation, args in [
            ("pack", ["pack", src, "--output", arc]),
            ("verify", ["verify", arc, "--full"]),
            ("list_page", ["list", arc, "--limit", "1000", "--json"]),
        ]:
            result["operations"][operation] = command([aiarc, *args], base)
            print(f"B07: {operation} done", flush=True)
        result["inspect"] = json.loads(
            subprocess.check_output([aiarc, "inspect", arc, "--json"])
        )
        result["archive_bytes"] = arc.stat().st_size
        samples = []
        rng = random.Random(result["seed"])
        for _ in range(32):
            start = rng.randrange(logical - 4096)
            target = base / "range"
            timing = command(
                [
                    aiarc,
                    "read",
                    arc,
                    "--path",
                    "zero.bin",
                    "--offset",
                    str(start),
                    "--length",
                    "4096",
                ],
                base,
                target,
            )
            if target.read_bytes() != bytes(4096):
                raise ValueError("B07 range mismatch")
            samples.append(dict(offset=start, **timing))
        result["ranges"] = samples
        result["operations"]["extract"] = command(
            [aiarc, "extract", arc, "--output", dest], base
        )
        print("B07: extract done", flush=True)
        if expected != manifest(dest):
            raise ValueError("B07 restored manifest mismatch")
        result["all_restored_blake3_match"] = True
    output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--aiarc", required=True, type=lambda p: Path(p).resolve(strict=True)
    )
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    check(args.aiarc, args.output)
