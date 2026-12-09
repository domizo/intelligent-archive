"""Native Windows snapshot verification and child-process interruption on local NTFS."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import os
import random
import runpy
import shutil
import struct
import subprocess
import tempfile
import time
import traceback


def digest(path):
    with path.open("rb") as source:
        h = sha256()
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
        return h.hexdigest()


def run(binary, *args, code=0):
    result = subprocess.run([binary, *args], capture_output=True, timeout=180)
    if result.returncode != code:
        raise RuntimeError((binary.name, [Path(str(a)).name for a in args], result.returncode,
                            result.stderr.decode(errors="replace")[-1000:]))
    return result.stdout


def get(cli, *args):
    return json.loads(run(cli, *args, "--json"))


def full(cli, path):
    if get(cli, "verify", path, "--full")["verified"] != "full":
        raise ValueError("full verification not reported")


def match_tree(root, expected):
    files = [{"path": p.relative_to(root).as_posix(), "size": p.stat().st_size, "sha256": digest(p)}
             for p in root.rglob("*") if p.is_file()]
    dirs = [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir()]
    if sorted(dirs) != sorted(expected["directories"]) or sorted(files, key=lambda x: x["path"]) != sorted(
            expected["files"], key=lambda x: x["path"]):
        raise ValueError("extracted tree or payload hash mismatch")
    return len(files)


def exchange(cli, old, archive, refs, work):
    work.mkdir()
    full(cli, archive)
    info = get(cli, "snapshot", "list", archive)
    gens = info["generations"]
    assert info["recovery_bytes"] == 0 and [g["generation"] for g in gens] == [1, 2]
    run(old, "verify", archive, "--structure", code=4)
    latest = work / "latest"
    run(cli, "extract", archive, "--output", latest)
    match_tree(latest, refs["gen2"])
    assert sha256(run(cli, "read", archive, "--path", "state.txt")).hexdigest() == digest(latest / "state.txt")
    item = next(f for f in refs["gen2"]["files"] if f["path"] == "duplicate.bin")
    assert item["size"] > 70000
    assert run(cli, "read", archive, "--path", "duplicate.bin", "--offset", "64001", "--length", "4000") == (
        latest / "duplicate.bin").read_bytes()[64001:68001]
    reports = []
    for gen in (1, 2):
        args = ("--generation", str(gen)) if gen == 1 else ()
        exported = work / f"export-{gen}.aiarc"
        run(cli, "snapshot", "export", archive, *args, "--output", exported)
        with exported.open("rb") as src:
            assert struct.unpack_from("<HH", src.read(12), 8) == (0, 1)
        full(old, exported)
        out = work / f"legacy-{gen}"
        run(old, "extract", exported, "--output", out)
        count = match_tree(out, refs["gen" + str(gen)])
        assert run(old, "read", exported, "--path", "state.txt") == (out / "state.txt").read_bytes()
        reports.append({"generation": gen, "format": "0.1", "sha256": digest(exported),
                        "legacy_full_verified": True, "matched_files": count})
    return {"history_sha256": digest(archive), "history_bytes": archive.stat().st_size,
            "commits": gens, "latest_tree_and_range_matched": True, "compact_exports": reports}


def interruption(cli, base_basic, work):
    work.mkdir()
    source = work / "source"
    source.mkdir()
    data = source / "payload.bin"
    # Non-repeating chunks make the DATA window large enough to observe on fast local storage.
    rng = random.Random(20261208)
    with data.open("xb") as f:
        for _ in range(96):
            f.write(rng.randbytes(1024 * 1024))
    basic = work / "changed.aiarc"
    run(cli, "pack", source, "--output", basic, "--compression", "fast")
    first = work / "base.aiarc"
    run(cli, "snapshot", "create", base_basic, "--output", first)
    committed = first.stat().st_size
    clean = work / "complete.aiarc"
    shutil.copyfile(first, clean)
    update = get(cli, "snapshot", "update", clean, basic)
    full(cli, clean)
    data_end = committed + 96 + update["appended_data_bytes"]
    assert update["start"] == committed and update["generation"] == 2
    history = work / "kill.aiarc"
    shutil.copyfile(first, history)
    # The open read handle supplies live EOF on NTFS even when directory enumeration
    # has cached the old length. No bytes are read while the writer owns its lock.
    with history.open("rb", buffering=0) as monitor:
        with subprocess.Popen([cli, "snapshot", "update", history, basic],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline and proc.poll() is None:
                    observed = os.fstat(monitor.fileno()).st_size
                    if committed + 96 < observed < data_end:
                        proc.kill()  # Terminate only the child just started above.
                        break
                    time.sleep(0.00025)
                else:
                    raise RuntimeError("could not observe the child writing uncommitted DATA")
                _, error = proc.communicate(timeout=20)
                if proc.returncode == 0:
                    raise RuntimeError(("child committed before termination", error))
                exit_code = proc.returncode
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=20)
    ended = history.stat().st_size
    assert committed + 96 < ended < data_end, (committed, observed, ended, data_end)
    with history.open("rb") as damaged:
        assert damaged.read(committed) == first.read_bytes()
        header = damaged.read(96)
        assert header[:8] == b"AIARCG02" and struct.unpack_from("<Q", header, 8)[0] == 2
        assert struct.unpack_from("<Q", header, 24)[0] == update["appended_data_bytes"]
    interrupted = get(cli, "snapshot", "list", history)
    assert [g["generation"] for g in interrupted["generations"]] == [1]
    assert interrupted["recovery_bytes"] == ended - committed
    full(cli, history)
    run(cli, "snapshot", "update", history, basic, code=7)
    removed = get(cli, "snapshot", "recover", history)["removed_bytes"]
    assert removed == ended - committed and history.read_bytes() == first.read_bytes()
    full(cli, history)
    retry = get(cli, "snapshot", "update", history, basic)
    assert retry == update
    full(cli, history)
    assert digest(history) == digest(clean)
    restored = work / "restored"
    run(cli, "extract", history, "--output", restored)
    assert digest(restored / "payload.bin") == digest(data)
    return {"process_exit": exit_code, "committed_bytes": committed, "first_observed_eof": observed,
            "terminated_eof": ended, "frame_data_start": committed + 96, "frame_data_end": data_end,
            "removed_bytes": removed, "recovered_byte_identical_to_base": True, "base_sha256": digest(first),
            "retry_sha256": digest(history), "clean_sha256": digest(clean), "payload_sha256": digest(data),
            "retry_commit": retry, "retry_full_verify_and_extraction": True}


def main():
    assert __debug__
    kit = Path(__file__).resolve().parent
    results = kit / "results"
    receipt = {"schema_version": 1, "job": "phase5-native-windows", "status": "failed"}
    try:
        manifest = json.loads((kit / "manifest.json").read_bytes())
        for path, expected in manifest["files"].items():
            assert digest(kit / path) == expected, path
        host = runpy.run_path(str(kit / "phase3_probe.py"))["environment"](kit, False)
        assert host["filesystem"] == "NTFS" and host["drive_type"] == 3
        receipt.update(environment=host, manifest_sha256=digest(kit / "manifest.json"))
        cli, old = kit / "aiarc.exe", kit / "legacy-aiarc.exe"
        receipt["binaries"] = {p.name: digest(p) for p in (cli, old)}
        assert b"snapshot" in run(cli, "--help").lower()
        previous_help = run(old, "--help")
        assert b"snapshot" not in previous_help.lower()
        (results / "legacy-help.txt").write_bytes(previous_help)
        receipt["legacy_has_no_snapshot_command"] = True
        expected_trees = json.loads((kit / "reference-manifest.json").read_bytes())
        receipt["exchange"] = {}
        with tempfile.TemporaryDirectory(prefix="native-", dir=kit) as temporary:
            work = Path(temporary)
            golden = kit / "snapshot-0.2.aiarc"
            full(cli, golden)
            basic = work / "golden-1.aiarc"
            run(cli, "snapshot", "export", golden, "--generation", "1", "--output", basic)
            assert basic.read_bytes() == (kit / "basic-0.1.aiarc").read_bytes()
            full(old, basic)
            receipt["golden_basic_sha256"] = digest(basic)
            for producer in manifest["import_producers"]:
                receipt["exchange"][producer] = exchange(cli, old, kit / (producer + ".aiarc"),
                        expected_trees[producer], work / (producer + "-verify"))
            inputs = []
            for gen in ("gen1", "gen2"):
                root = kit / "reference" / "windows" / gen
                refs = expected_trees["windows"][gen]
                # ZIP stores files individually; make the explicit empty reference dirs.
                for directory in refs["directories"]:
                    (root / directory).mkdir(parents=True, exist_ok=True)
                match_tree(root, refs)
                basic_gen = work / (gen + ".aiarc")
                run(cli, "pack", root, "--output", basic_gen)
                inputs.append(basic_gen)
            history = work / "windows.aiarc"
            run(cli, "snapshot", "create", inputs[0], "--output", history)
            original = history.read_bytes()
            run(cli, "snapshot", "update", history, inputs[1])
            assert history.read_bytes().startswith(original)
            receipt["exchange"]["windows"] = exchange(cli, old, history, expected_trees["windows"],
                                                       work / "windows-verify")
            shutil.copyfile(history, results / "windows.aiarc")
            if shutil.disk_usage(work).free < 700 * 1024 * 1024:
                raise RuntimeError("at least 700 MiB of local scratch space is required")
            receipt["interruption"] = interruption(cli, basic, work / "interruption")
        receipt["status"] = "passed"
    except Exception:
        receipt["error"] = traceback.format_exc()
        raise
    finally:
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        with (results / "receipt.json").open("x", encoding="utf-8") as log:
            json.dump(receipt, log, ensure_ascii=False, indent=2)
            log.write("\n")


if __name__ == "__main__":
    main()
