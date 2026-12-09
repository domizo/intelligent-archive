"""Exercise offline differential sync on the designated fixed NTFS host."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256, shake_256
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import traceback


ASSETS = ("aiarc.exe", "legacy-aiarc.exe")
CHECKS = (
    "macos-inbound-and-legacy-verify",
    "windows-update-and-historical-pull",
    "concurrent-commit-and-output",
    "ntfs-junction-and-existing-output",
    "missing-and-corrupted-objects",
    "interruption-and-zero-byte-retry",
)


def stable_originals():
    return {
        "00-stable.bin": shake_256(b"Intelligent Archive delta sync exchange").digest(2 << 20),
        "docs": None,
        "空": None,
    }


def macos_originals():
    return {
        **stable_originals(),
        "docs/差分.txt": b"revision 1\n",
        "docs/old.txt": b"Removed from the next revision.\n",
    }


def windows_originals():
    return {
        **stable_originals(),
        "docs/差分.txt": b"revision 2 on Windows\n",
        "docs/追記.txt": "Windowsで追加した合成データ\n".encode(),
    }


def store_inventory(delta, store):
    assert set(path.name for path in store.iterdir()) == {"HEAD", "LOCK", "objects"}
    objects = list((store / "objects").iterdir())
    assert all(path.is_file() and delta.HASH.fullmatch(path.name) for path in objects)
    return {p.relative_to(store).as_posix(): delta.digest(p)
            for p in [store / "HEAD", store / "LOCK", *objects]}


def checked_pull(delta, cli, legacy, store, archive, output, token, revision, *, historical=False):
    flags = ("--manifest", token) if historical else ()
    report = delta.response(delta.invoke(cli, "pull", store, "--output", output, *flags))
    assert report["manifest"] == token and report["revision"] == revision, report
    assert report["archive_bytes"] == archive.stat().st_size
    assert output.read_bytes() == archive.read_bytes()
    delta.full(cli, output)
    delta.full(legacy, output)
    return report


@contextmanager
def junction(link, target):
    # Fixed sibling basenames keep shell metacharacters out of the one cmd built-in.
    assert link.parent == target.parent and target.is_dir() and not link.exists()
    cmd = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
    result = subprocess.run([cmd, "/d", "/c", "mklink", "/j", link.name, target.name],
                            cwd=link.parent, capture_output=True, timeout=30)
    assert result.returncode == 0, (result.returncode, result.stderr)
    try:
        assert link.is_junction(), "NTFS junction precondition failed"
        yield link
    finally:
        if link.is_junction():
            link.rmdir()


def paths_fail_closed(delta, cli, store, work, current):
    marker = b"keep these bytes outside the rejected path"
    existing = work / "existing.aiarc"
    existing.write_bytes(marker)
    results = {
        "existing_output": delta.rejected(
            delta.invoke(cli, "pull", store, "--output", existing), code=7),
        "existing_store": delta.rejected(delta.invoke(cli, "init", store), code=7),
    }
    assert existing.read_bytes() == marker and delta.head(cli, store) == current
    missing = work / "unpublished.aiarc"
    with junction(work / "store-alias", store) as alias:
        results["junction_store"] = delta.rejected(
            delta.invoke(cli, "pull", alias, "--output", missing), code=7)
        assert not missing.exists()

    outside = work / "outside"
    outside.mkdir()
    (outside / "marker").write_bytes(marker)
    with junction(work / "output-alias", outside) as alias:
        results["junction_output_parent"] = delta.rejected(
            delta.invoke(cli, "pull", store, "--output", alias / "new.aiarc"), code=7)
    assert {p.name: p.read_bytes() for p in outside.iterdir()} == {"marker": marker}

    another = work / "junction-objects"
    shutil.copytree(store, another)
    original = store_inventory(delta, another)
    objects, target = another / "objects", another / "real-objects"
    objects.rename(target)
    with junction(objects, target):
        results["junction_objects"] = delta.rejected(
            delta.invoke(cli, "pull", another, "--output", missing), code=7)
    target.rename(objects)
    assert store_inventory(delta, another) == original
    assert not missing.exists() and delta.head(cli, store) == current
    return results


def objects_fail_closed(delta, cli, store, current, prior, windows, mac, work, originals):
    fault_store = work / "fault-store"
    shutil.copytree(store, fault_store)
    objects = fault_store / "objects"
    manifest = objects / current
    new_objects = delta.blobs(fault_store) - originals - {current}
    object_path = max((objects / key for key in sorted(new_objects)), key=lambda p: p.stat().st_size)
    missing = work / "unpublished.aiarc"
    results = {}

    def reject(label, code):
        results[label] = delta.rejected(delta.invoke(cli, "pull", fault_store, "--output", missing),
                                        code=code)
        assert not missing.exists() and delta.head(cli, fault_store) == current

    payload = object_path.read_bytes()
    object_path.unlink()
    reject("missing_object", 5)
    delta.pull(cli, fault_store, work / "old-with-object-missing.aiarc", mac, manifest=prior)
    object_path.write_bytes(bytes((payload[0] ^ 1,)) + payload[1:])
    reject("corrupted_object", 3)
    object_path.write_bytes(payload)

    manifest_bytes = manifest.read_bytes()
    manifest.write_bytes(bytes((manifest_bytes[0] ^ 1,)) + manifest_bytes[1:])
    reject("corrupted_manifest", 3)
    manifest.write_bytes(manifest_bytes)
    assert store_inventory(delta, fault_store) == store_inventory(delta, store)
    delta.pull(cli, fault_store, work / "after-faults.aiarc", windows, expected=current)
    return results


@contextmanager
def hold_commit_lock(path):
    import msvcrt

    # The Rust Windows File::lock call covers the byte at offset zero, even on
    # an empty LOCK file. An overlapping CRT lock blocks only its commit step.
    with path.open("r+b", buffering=0) as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def interruption(delta, cli, mac, windows, baseline, work):
    store = work / "interrupted-store"
    delta.init(cli, store)
    initial = delta.push(cli, store, mac, None)
    prior = initial["manifest"]
    assert prior == baseline["previous_manifest"], initial
    original = delta.blobs(store)
    expected_count = baseline["objects_written"]
    assert expected_count > 0
    command = delta.command(cli, "push", store, windows, "--expect", prior)
    with hold_commit_lock(store / "LOCK"):
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and proc.poll() is None:
                    added = delta.blobs(store) - original
                    if len(added) == expected_count:
                        break
                    time.sleep(0.005)
                else:
                    raise RuntimeError("could not observe all staged objects before commit")
                assert baseline["manifest"] in added
                assert proc.poll() is None and delta.head(cli, store) == prior
            finally:
                if proc.poll() is None:
                    proc.kill()  # Terminate only the child launched by this test.
                stdout, stderr = proc.communicate(timeout=15)
            assert proc.returncode != 0 and not stdout, (proc.returncode, stdout, stderr)
            process_exit = proc.returncode

    assert delta.head(cli, store) == prior and delta.blobs(store) - original == added
    uncommitted = work / "uncommitted.aiarc"
    delta.rejected(delta.invoke(cli, "pull", store, "--manifest", baseline["manifest"],
                                "--output", uncommitted), code=7)
    assert not uncommitted.exists()
    delta.pull(cli, store, work / "after-stop-old.aiarc", mac, expected=prior)
    retry = delta.push(cli, store, windows, prior)
    assert retry["manifest"] == baseline["manifest"] and retry["objects_written"] == retry["bytes_written"] == 0
    assert delta.blobs(store) - original == added
    delta.pull(cli, store, work / "after-retry-new.aiarc", windows, expected=retry["manifest"])
    return {"process_exit": process_exit, "objects_staged": len(added), "retry": retry,
            "head_unchanged_before_retry": True, "uncommitted_manifest_rejected": True}


def verify(delta, kit, work, results, receipt):
    mac, mac_store = kit / "macos.aiarc", kit / "mac-store"
    cli, legacy = (kit / name for name in ASSETS)
    checks = receipt["checks"]
    exchange = receipt["exchange"] = {}
    store = work / "store"
    shutil.copytree(mac_store, store)
    original_inventory = store_inventory(delta, mac_store)
    original_objects = delta.blobs(store)
    initial = delta.head(cli, store)
    assert initial is not None and original_inventory == store_inventory(delta, store)
    exchange["initial_manifest"] = initial
    exchange["initial_archive_sha256"] = delta.digest(mac)
    inbound = work / "inbound.aiarc"
    exchange["initial_pull"] = checked_pull(delta, cli, legacy, store, mac, inbound, initial, 1)
    delta.verify_tree(legacy, inbound, macos_originals())
    checks.append(CHECKS[0])

    originals = windows_originals()
    windows = delta.make_basic(cli, work, 2, originals)
    update = exchange["push"] = delta.push(cli, store, windows, initial)
    assert 0 < update["bytes_written"] < windows.stat().st_size and update["objects_reused"] > 0
    delta.verify_transfer(store, update, original_objects)
    current = update["manifest"]
    exchange["windows_archive_sha256"] = delta.digest(windows)
    exchange["pull_prior"] = checked_pull(delta, cli, legacy, store, mac, work / "prior.aiarc",
                                          initial, 1, historical=True)
    newest = work / "current.aiarc"
    exchange["pull_current"] = checked_pull(delta, cli, legacy, store, windows, newest, current, 2)
    delta.verify_tree(legacy, newest, originals)
    checks.append(CHECKS[1])

    race_store = work / "race-store"
    shutil.copytree(mac_store, race_store)
    alternative = delta.make_basic(cli, work, 4, {**originals, "docs/競合.txt": b"alternative\n"})
    receipt["races"] = delta.races(cli, race_store, initial, [windows, alternative], work)
    assert receipt["races"]["writer_exits"] == receipt["races"]["reader_exits"] == [0, 7]
    checks.append(CHECKS[2])

    receipt["faults"] = paths_fail_closed(delta, cli, store, work, current)
    checks.append(CHECKS[3])
    receipt["faults"].update(objects_fail_closed(delta, cli, store, current, initial, windows, mac,
                                                 work, original_objects))
    checks.append(CHECKS[4])

    receipt["interruption"] = interruption(delta, cli, mac, windows, update, work)
    checks.append(CHECKS[5])
    assert store_inventory(delta, mac_store) == original_inventory
    assert delta.digest(mac) == exchange["initial_archive_sha256"]
    store_inventory(delta, store)
    shutil.copyfile(windows, results / "windows.aiarc")
    shutil.copytree(store, results / "store")


def main():
    assert __debug__, "validation requires Python assertions"
    kit = Path(__file__).resolve().parent
    results = kit / "results"
    receipt = {"schema_version": 1, "job": "phase5-delta-sync-native", "status": "failed", "checks": []}
    try:
        manifest_path = kit / "manifest.json"
        receipt["manifest_sha256"] = sha256(manifest_path.read_bytes()).hexdigest()
        manifest = json.loads(manifest_path.read_bytes())
        assert manifest["schema_version"] == 1 and manifest["target"] == "x86_64-pc-windows-gnullvm"
        for name, expected in manifest["files"].items():
            assert sha256((kit / name).read_bytes()).hexdigest() == expected, name
        environment = runpy.run_path(str(kit / "phase3_probe.py"))["environment"](kit, False)
        assert (environment["filesystem"], environment["drive_type"]) == ("NTFS", 3)
        receipt.update(environment=environment,
                       binaries={name: manifest["files"][name] for name in ASSETS})
        # The embeddable distribution's _pth omits the kit root. These files were
        # verified above along with the rest of the package before being imported.
        sys.path.append(str(kit))
        import delta_sync as delta

        with tempfile.TemporaryDirectory(dir=kit, prefix="delta-sync-native-") as temporary:
            verify(delta, kit, Path(temporary), results, receipt)
        receipt["status"] = "passed"
        print(f"{len(receipt['checks'])} Windows native delta sync checks passed")
    except Exception:
        receipt["error"] = traceback.format_exc()
        raise
    finally:
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        with (results / "receipt.json").open("x", encoding="utf-8") as output:
            json.dump(receipt, output, ensure_ascii=False, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()
