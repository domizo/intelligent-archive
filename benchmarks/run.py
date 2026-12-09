"""Run safe, synthetic, single-host format comparisons. Requires a POSIX host."""

import argparse
import hashlib
import json
import math
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import apsw
import blake3
import fastcdc
import zstandard as zstd

from experiments.corpus import SEED, generate, manifest
from experiments.sqlite_poc import pack, verify


def measured(pid, started):
    _, status, usage = os.wait4(pid, 0)
    if os.waitstatus_to_exitcode(status):
        raise RuntimeError(f"benchmark process failed ({status})")
    return dict(
        wall_s=(time.monotonic_ns() - started) / 1e9,
        cpu_s=usage.ru_utime + usage.ru_stime,
        peak_rss_bytes=usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
    )


def command(args, workdir, output=None):
    started = time.monotonic_ns()
    with output.open("wb") if output else open(os.devnull, "wb") as sink:
        proc = subprocess.Popen(
            args,
            stdout=sink,
            cwd=workdir,
            env={**os.environ, "TZ": "UTC", "COPYFILE_DISABLE": "1"},
        )
        try:
            return measured(proc.pid, started)
        finally:
            # wait4 already consumed the child.
            proc.returncode = 0


def group_summary(rows, keys):
    groups = {}
    for row in rows:
        group = tuple(row[k] for k in keys)
        groups.setdefault(group, []).append(row)
    result = []
    for group, samples in groups.items():
        result.append(
            dict(
                zip(keys, group),
                runs=len(samples),
                archive_bytes=samples[0]["archive_bytes"],
                **{
                    field: {
                        k: f(values)
                        for k, f in [
                            ("median", statistics.median),
                            ("min", min),
                            ("max", max),
                        ]
                    }
                    for field in ("wall_s", "cpu_s", "peak_rss_bytes")
                    for values in [[s[field] for s in samples]]
                },
            )
        )
    return result


def manifest_summary(entries):
    return dict(
        files=sum(v is not None for v in entries.values()),
        dirs=sum(v is None for v in entries.values()),
        logical=sum(v[0] for v in entries.values() if v is not None),
        blake3=blake3.blake3(
            json.dumps(entries, separators=(",", ":"), sort_keys=True).encode()
        ).hexdigest(),
    )


def run_poc(src, expected, work, repeats):
    rows = []
    for split, avg, level in (
        [("cdc", a, 3) for a in (64, 256, 1024)]
        + [("cdc", 64, level) for level in (1, 9, 15)]
        + [("fixed", 64, 3), ("file", 64, 3)]
    ):
        for trial in range(repeats):
            with tempfile.TemporaryDirectory(dir=work) as d:
                dest = Path(d)
                archive = dest / "test.aiarc-poc"
                receipt = dest / "receipt"
                started = time.monotonic_ns()
                pid = os.fork()
                if pid == 0:
                    try:
                        stats = pack(src, archive, avg << 10, level, split)
                        receipt.write_text(json.dumps(stats))
                    except BaseException:
                        import traceback

                        traceback.print_exc()
                        os._exit(1)
                    os._exit(0)
                elapsed = measured(pid, started)
                stats = json.loads(receipt.read_text())
                reads = verify(
                    src,
                    archive,
                    dest / "restored",
                    expected,
                    allow_whole_file=(split == "file"),
                )
                rows.append(
                    dict(
                        split=split,
                        avg_kib=avg,
                        level=level,
                        trial=trial,
                        archive_bytes=archive.stat().st_size,
                        **stats,
                        **reads,
                        **elapsed,
                    )
                )
    return rows


def baseline_tools(aiarc):
    tools = ["zip", "tar.zst"]
    if aiarc:
        tools.append("aiarc")
    if shutil.which("7zz"):
        tools.append("7zz")
    return tools


def run_archive(method, src, expected, run, aiarc, setting=None):
    archive = run / {"zip": "bundle.zip", "7zz": "bundle.7z"}.get(method, "bundle")
    restored = run / "restored"
    selected = run / "selection"
    listing = run / "listing"
    trial_stats = {}
    reference = max(
        (n for n in expected if expected[n] is not None), key=lambda n: expected[n][0]
    )
    if method == "zip":
        create = [
            "zip",
            "-q",
            "-X",
            "-r",
            *(["-" + str(setting)] if setting else []),
            archive,
            ".",
        ]
        unpack = ["unzip", "-qq", archive, "-d", restored]
        inspect = ["unzip", "-Z1", archive]
        check = ["unzip", "-tq", archive]
        select = ["unzip", "-p", archive, reference]
    elif method == "tar.zst":
        create = [
            "tar",
            "--use-compress-program",
            f"zstd -q -T1 -{setting or 3}",
            "-cf",
            archive,
            ".",
        ]
        read = ["tar", "--use-compress-program", "zstd -q -d"]
        unpack = [*read, "-xf", archive, "-C", restored]
        inspect = [*read, "-tf", archive]
        check = [
            "zstd",
            "-qt",
            archive,
        ]  # Frame checksum, plus independent digest validation after extraction.
        select = [*read, "-xOf", archive, "./" + reference]
        restored.mkdir()
    elif method == "7zz":
        create = ["7zz", "a", "-t7z", "-mmt=1", "-mx=5", archive, "."]
        unpack = ["7zz", "x", archive, "-o" + str(restored)]
        inspect = ["7zz", "l", archive]
        check = ["7zz", "t", archive]
        select = ["7zz", "x", "-so", archive, reference]
    else:
        create = [
            aiarc,
            "pack",
            src,
            "--output",
            archive,
            "--compression",
            setting or "balanced",
        ]
        unpack = [aiarc, "extract", archive, "--output", restored]
        inspect = [aiarc, "list", archive, "--limit", "1000", "--json"]
        check = [aiarc, "verify", archive, "--full"]
        select = [aiarc, "read", archive, "--path", reference]
    trial_stats["pack"] = command(create, src)
    trial_stats["list"] = command(inspect, run, listing)
    trial_stats["verify"] = command(check, run)
    trial_stats["read_file"] = command(select, run, selected)
    if blake3.blake3(selected.read_bytes()).hexdigest() != expected[reference][1]:
        raise ValueError(f"{method}: selected file differs")
    trial_stats["extract"] = command(unpack, run)
    if manifest(restored) != expected:
        raise ValueError(f"{method}: restored corpus differs")
    size = archive.stat().st_size
    stats = None
    if method == "aiarc":
        stats = json.loads(
            subprocess.check_output([aiarc, "inspect", archive, "--json"])
        )
    return size, trial_stats, stats, archive


def profiles(aiarc, src, expected, work, repeats):
    rows = []
    for trial in range(repeats):
        names = ["fast", "balanced", "high"]
        for profile in names[trial % 3 :] + names[: trial % 3]:
            with tempfile.TemporaryDirectory(dir=work) as d:
                base = Path(d)
                archive = base / "bundle"
                out = base / "tree"
                timing = command(
                    [aiarc, "pack", src, "--output", archive, "--compression", profile],
                    base,
                )
                command([aiarc, "verify", archive, "--full"], base)
                command([aiarc, "extract", archive, "--output", out], base)
                if manifest(out) != expected:
                    raise ValueError("compression profile round trip failed")
                rows.append(
                    dict(
                        profile=profile,
                        trial=trial,
                        archive_bytes=archive.stat().st_size,
                        **timing,
                    )
                )
    return rows


def sample_ranges(archive, aiarc, probe, src, expected, run):
    rng = random.Random(SEED + 1)
    candidates = [name for name, v in expected.items() if v and v[0] >= 4096]
    samples = []
    for _ in range(32):
        name = rng.choice(candidates)
        start = rng.randrange(expected[name][0] - 4096 + 1)
        output = run / "range.bytes"
        timing = command(
            [
                aiarc,
                "read",
                archive,
                "--path",
                name,
                "--offset",
                str(start),
                "--length",
                "4096",
            ],
            run,
            output,
        )
        with (src / name).open("rb") as inp:
            inp.seek(start)
            if inp.read(4096) != output.read_bytes():
                raise ValueError("incorrect CLI range")
        details = subprocess.check_output(
            [probe, archive, name, str(start), "4096"], text=True
        ).split()
        if blake3.blake3(output.read_bytes()).hexdigest() != details[-1]:
            raise ValueError("metered Reader disagrees with CLI")
        columns = (
            "open_bytes",
            "data_requests",
            "stored_bytes",
            "decoded_bytes",
            "warm_stored_bytes",
            "range_us",
            "warm_range_us",
        )
        samples.append(
            dict(
                path=name,
                offset=start,
                **dict(zip(columns, map(int, details[:-1]))),
                **timing,
            )
        )
    ticks = sorted(v["wall_s"] for v in samples)
    return dict(
        samples=samples,
        p50_s=statistics.median(ticks),
        p95_s=ticks[math.ceil(0.95 * len(ticks)) - 1],
    )


def environment():
    def version(args):
        return subprocess.check_output(
            args, stderr=subprocess.STDOUT, text=True
        ).splitlines()[0]

    return dict(
        os=platform.platform(),
        machine=platform.machine(),
        python=platform.python_version(),
        apsw=apsw.apswversion(),
        sqlite=apsw.sqlitelibversion(),
        fastcdc=fastcdc.__version__,
        python_zstd=zstd.__version__,
        python_zstd_library=zstd.ZSTD_VERSION,
        blake3=blake3.__version__,
        zip="Info-ZIP 3.0"
        if "Zip 3.0" in subprocess.check_output(["zip", "-v"], text=True)
        else version(["zip", "-v"]),
        sevenzip=(
            subprocess.check_output(["7zz", "i"], text=True).strip().splitlines()[0]
            if shutil.which("7zz")
            else None
        ),
        tar=version(["tar", "--version"]),
        zstd=version(["zstd", "--version"]),
        optional={
            name: bool(shutil.which(name))
            for name in ["7zz", "7z", "mkdwarfs", "dotrag"]
        },
    )


def run(args):
    result = dict(
        environment=environment(),
        seed=SEED,
        samples_per_setting=args.repeats,
        phase=args.phase,
    )
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp).resolve()
        if args.aiarc:
            result["binaries_sha256"] = {}
            for label in ("aiarc", "probe"):
                binary = work / label
                shutil.copy2(getattr(args, label), binary)
                result["binaries_sha256"][label] = hashlib.sha256(
                    binary.read_bytes()
                ).hexdigest()
                setattr(args, label, binary)
        src = work / "source"
        generate(src)
        expected = manifest(src)
        result["datasets"] = {
            p.name: manifest_summary(manifest(p)) for p in sorted(src.iterdir())
        }
        result["datasets"]["combined"] = manifest_summary(expected)
        if args.phase == "p0":
            rows = run_poc(src, expected, work, args.repeats)
            result["poc_trials"] = rows
            result["poc_summary"] = group_summary(rows, ["split", "avg_kib", "level"])
        rows = []
        result["inspect"] = {}
        for group, folder in [("combined", src)] + [
            (p.name, p) for p in sorted(src.iterdir())
        ]:
            entries = expected if folder == src else manifest(folder)
            for trial in range(args.repeats):
                methods = baseline_tools(args.aiarc)
                for method in (
                    methods[trial % len(methods) :] + methods[: trial % len(methods)]
                ):
                    with tempfile.TemporaryDirectory(dir=work) as d:
                        run_dir = Path(d)
                        size, elapsed, stats, archive = run_archive(
                            method, folder, entries, run_dir, args.aiarc
                        )
                        rows.extend(
                            dict(
                                dataset=group,
                                method=method,
                                operation=op,
                                trial=trial,
                                archive_bytes=size,
                                **timing,
                            )
                            for op, timing in elapsed.items()
                        )
                        if stats:
                            result["inspect"][group] = stats
                            if group == "combined" and trial == 0:
                                result["random_ranges"] = sample_ranges(
                                    archive,
                                    args.aiarc,
                                    args.probe,
                                    src,
                                    expected,
                                    run_dir,
                                )
            print(f"{args.phase}: {group} verified", file=sys.stderr, flush=True)
        if args.phase == "p1":
            result["profile_trials"] = profiles(
                args.aiarc, src, expected, work, args.repeats
            )
            result["profile_summary"] = group_summary(
                result["profile_trials"], ["profile"]
            )
    result["baseline_trials"] = rows
    result["summary"] = group_summary(rows, ["dataset", "method", "operation"])
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["p0", "p1"])
    parser.add_argument("--aiarc", type=lambda p: Path(p).resolve(strict=True))
    parser.add_argument("--probe", type=lambda p: Path(p).resolve(strict=True))
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (
        (args.phase == "p1") != bool(args.aiarc)
        or bool(args.aiarc) != bool(args.probe)
        or args.repeats < 3
    ):
        parser.error(
            "p1 requires --aiarc and --probe. At least three trials per group are required."
        )
    run(args)
