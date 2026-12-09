"""Verify offline sync-store compaction on the designated fixed NTFS host."""

from datetime import datetime, timezone
from hashlib import sha256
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


ASSETS = ("aiarc.exe", "previous-aiarc.exe")
CHECKS = (
    "macos-inbound-and-legacy-verify",
    "compact-and-restore-all",
    "old-cli-append-and-current-restore",
    "concurrent-output",
    "ntfs-junction-and-existing-output",
    "reject-missing-and-corrupt-history",
)
REJECTIONS = {
    "missing_historical_object": 5,
    "corrupt_historical_object": 3,
    "missing_historical_manifest": 5,
    "corrupt_historical_manifest": 3,
    "existing_output": 7,
    "output_is_source": 7,
    "nested_output": 7,
    "nested_output_case_alias": 7,
    "junction_source": 7,
    "junction_output_parent": 7,
    "junction_objects": 7,
}


def verify_junctions(delta, harness, win, cli, source, work):
    errors = {}
    absent = work / "junction-refused"

    def refuse(label, input_store, output):
        errors[label] = delta.rejected(
            delta.invoke(cli, "compact", input_store, "--output", output), code=7)
        assert not os.path.lexists(output)

    with win.junction(work / "junction-source", source) as alias:
        refuse("junction_source", alias, absent)

    outside = work / "outside"
    outside.mkdir()
    marker = b"preserve the contents behind the junction"
    (outside / "marker").write_bytes(marker)
    with win.junction(work / "junction-output", outside) as alias:
        refuse("junction_output_parent", source, alias / "compacted")
    assert {entry.name: entry.read_bytes() for entry in outside.iterdir()} == {"marker": marker}

    copied = work / "junction-objects-store"
    shutil.copytree(source, copied)
    before = harness.inventory(copied)
    objects, real = copied / "objects", copied / "real-objects"
    objects.rename(real)
    with win.junction(objects, real):
        refuse("junction_objects", copied, absent)
    real.rename(objects)
    assert harness.inventory(copied) == before
    assert not list(work.glob(".aiarc-sync-store-*"))
    return errors


def verify_pending_writer(delta, harness, win, cli, previous, source, archive, expected, append, work):
    # The writer adds the same manifest already observed in the old-CLI append test.
    # Holding LOCK keeps HEAD fixed while the immutable object becomes visible.
    update_source, compacted = work / "live-source", work / "while-writer-waited"
    shutil.copytree(source, update_source)
    original = delta.blobs(update_source)
    pending = append["manifest"]
    initial = expected["manifest"]
    assert pending not in original and append["objects_written"] == 1
    command = delta.command(previous, "push", update_source, archive, "--expect", initial)
    with win.hold_commit_lock(update_source / "LOCK"):
        writer = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 30
            while writer.poll() is None and time.monotonic() < deadline:
                if delta.blobs(update_source) == original | {pending}:
                    break
                time.sleep(0.005)
            else:
                raise RuntimeError("did not observe a staged manifest before the locked commit")
            assert writer.poll() is None and delta.head(cli, update_source) == initial
            got = harness.compact(cli, update_source, compacted)
            assert got == {**expected, "omitted_objects": expected["omitted_objects"] + 1,
                           "omitted_bytes": expected["omitted_bytes"] + append["bytes_written"]}
            assert writer.poll() is None and delta.head(cli, compacted) == initial
            assert pending not in delta.blobs(compacted)
        except BaseException:
            if writer.poll() is None:
                writer.kill()
            writer.communicate(timeout=15)
            raise
    try:
        stdout, stderr = writer.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        writer.kill()
        writer.communicate(timeout=15)
        raise
    assert writer.returncode == 0 and json.loads(stdout) == append, (writer.returncode, stdout, stderr)
    assert delta.head(cli, update_source) == pending and delta.head(cli, compacted) == initial
    delta.pull(cli, update_source, work / "live-committed.aiarc", archive, expected=pending)
    return {"staged_manifest": pending, "staged_objects": 1,
            "compaction": got, "committed_after_compaction": True}


def verify(delta, harness, win, kit, work, results, receipt):
    cli, previous = (kit / name for name in ASSETS)
    packaged_store = kit / "source-store"
    source = work / "source-store"
    shutil.copytree(packaged_store, source)
    info = json.loads((kit / "input.json").read_bytes())
    immutable_source = harness.inventory(source)
    assert info["schema_version"] == 1 and len(info["revisions"]) == 3
    assert immutable_source == harness.inventory(packaged_store)
    assert {path: value for path, (kind, value) in immutable_source.items()
            if kind == "file"} == info["input_inventory_sha256"]

    revisions = info["revisions"]
    manifests = [item["manifest"] for item in revisions]
    assert len(set(manifests)) == 3 and all(delta.HASH.fullmatch(token) for token in manifests)
    current = manifests[-1]
    assert delta.head(previous, source) == current and delta.head(cli, source) == current
    objects = delta.blobs(source)
    retained = set(manifests) | set().union(*(harness.manifest_pieces(source, token) for token in manifests))
    omitted = objects - retained
    assert retained <= objects and info["orphan"]["manifest"] in omitted
    assert len(retained) == info["retained_objects"]
    assert (len(omitted), harness.bytes_for(source, omitted)) == (info["orphan"]["objects"], info["orphan"]["bytes"])
    assert {item.name for item in (source / "objects").iterdir()} - objects == {".aiarc-sync-obsolete"}
    expected = harness.receipt_for(source, retained, omitted, current, len(revisions), 1)
    assert expected["bytes_written"] == info["retained_bytes"]

    references = []
    for number, item in enumerate(revisions, 1):
        assert item["path"] == f"revision-{number}.aiarc"
        archive = kit / item["path"]
        assert (archive.stat().st_size, delta.digest(archive)) == (item["bytes"], item["sha256"])
        delta.pull(previous, source, work / f"inbound-{number}.aiarc", archive, manifest=item["manifest"])
        references.append(archive)
    receipt["checks"].append(CHECKS[0])

    destination = work / "compacted-store"
    started = time.perf_counter_ns()
    report = harness.compact(cli, source, destination)
    receipt["elapsed_ms"] = (time.perf_counter_ns() - started) / 1_000_000
    receipt["compaction"] = report
    assert report == expected and delta.head(cli, destination) == current
    assert set(harness.inventory(destination)) == {"HEAD", "LOCK", "objects",
                                                        *(f"objects/{token}" for token in retained)}
    assert (destination / "HEAD").read_bytes() == (source / "HEAD").read_bytes()
    assert (destination / "LOCK").read_bytes() == b""
    for token in retained:
        original = harness.object_path(source, token)
        copied = harness.object_path(destination, token)
        assert copied.read_bytes() == original.read_bytes() and not copied.samefile(original)
    restored = []
    for number, (item, archive) in enumerate(zip(revisions, references, strict=True), 1):
        token = item["manifest"]
        assert delta.pull(cli, destination, work / f"restored-{number}.aiarc",
                          archive, manifest=token) == item["sha256"]
        assert delta.pull(previous, destination, work / f"old-cli-{number}.aiarc",
                          archive, manifest=token) == item["sha256"]
        restored.append({"revision": number, "manifest": token, "archive_bytes": item["bytes"],
                         "sha256": item["sha256"]})
    uncommitted = work / "uncommitted.aiarc"
    delta.rejected(delta.invoke(cli, "pull", destination, "--output", uncommitted,
                                "--manifest", info["orphan"]["manifest"]), code=7)
    assert not uncommitted.exists()
    receipt["restored"] = restored
    receipt["checks"].append(CHECKS[1])

    append_destination = work / "append-store"
    shutil.copytree(destination, append_destination)
    append = delta.push(previous, append_destination, references[0], current)
    assert append["revision"] == 4 and append["objects_written"] == 1
    delta.verify_transfer(append_destination, append, retained)
    delta.pull(cli, append_destination, work / "revision-4-restored.aiarc", references[0],
               expected=append["manifest"])
    assert delta.head(cli, destination) == current
    receipt["append"] = append
    receipt["checks"].append(CHECKS[2])

    receipt["races"] = {"output_exits": harness.check_paths(cli, source, destination, expected, work)}
    receipt["concurrent_writer"] = verify_pending_writer(
        delta, harness, win, cli, previous, source, references[0], expected, append, work)
    receipt["checks"].append(CHECKS[3])

    receipt["rejected"] = verify_junctions(delta, harness, win, cli, source, work)
    receipt["checks"].append(CHECKS[4])
    receipt["rejected"].update(harness.check_rejections(cli, work, source, manifests))
    if os.name == "nt":
        assert receipt["rejected"] == REJECTIONS
    receipt["checks"].append(CHECKS[5])

    assert harness.inventory(source) == immutable_source == harness.inventory(packaged_store)
    receipt["source_unchanged"] = True
    shutil.copytree(destination, results / "store")


def main():
    assert __debug__, "validation requires Python assertions"
    kit = Path(__file__).resolve().parent
    results = kit / "results"
    receipt = {"schema_version": 1, "job": "phase5-sync-compaction-native",
               "status": "failed", "checks": []}
    try:
        manifest_bytes = (kit / "manifest.json").read_bytes()
        receipt["manifest_sha256"] = sha256(manifest_bytes).hexdigest()
        manifest = json.loads(manifest_bytes)
        assert manifest["schema_version"] == 1 and manifest["target"] == "x86_64-pc-windows-gnullvm"
        for name, expected in manifest["files"].items():
            assert sha256((kit / name).read_bytes()).hexdigest() == expected, name
        environment = runpy.run_path(str(kit / "phase3_probe.py"))["environment"](kit, False)
        assert (environment["filesystem"], environment["drive_type"]) == ("NTFS", 3)
        receipt.update(environment=environment,
                       binaries={name: manifest["files"][name] for name in ASSETS})
        # The embeddable Python distribution omits the script directory from its search path.
        sys.path.append(str(kit))
        import delta_sync as delta
        import sync_compaction as harness
        import windows_delta_sync_probe as win

        with tempfile.TemporaryDirectory(dir=kit, prefix="sync-compact-native-") as temporary:
            verify(delta, harness, win, kit, Path(temporary), results, receipt)
        receipt["status"] = "passed"
        print(f"{len(receipt['checks'])} Windows native sync-compaction checks passed")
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
