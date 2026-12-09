"""Verify the NTFS compaction receipt and replay the returned store on macOS."""

import argparse
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import sys
import tempfile
import zipfile

from compaction import ROOT, cli_json, digest, full
from delta_sync import HASH
from sync_compaction import compact
from windows_delta_sync_return import (CONTROL_LIMITS, matches_windows_test_address, materialize_store,
                                       read_member, read_regular, returned_files, store_limit)
from windows_sync_compaction_probe import ASSETS, CHECKS, REJECTIONS

ARCHIVES = tuple(f"revision-{revision}.aiarc" for revision in range(1, 4))
STORE_PREFIX = "source-store/"
TEMP_OBJECT = "objects/.aiarc-sync-obsolete"


def kit_inputs(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        names = {entry.orig_filename for entry in entries}
        if len(entries) > 160 or len(names) != len(entries):
            raise ValueError("unexpected kit member inventory")
        manifest = read_member(bundle, bundle.getinfo("manifest.json"), 128 << 10)
        metadata = json.loads(manifest)
        assert (metadata["schema_version"], metadata["target"]) == (1, "x86_64-pc-windows-gnullvm")
        hashes = metadata["files"]
        assert names == {"manifest.json", *hashes}
        source_files = {}
        for name in hashes:
            if name.startswith(STORE_PREFIX):
                local = name.removeprefix(STORE_PREFIX)
                limit = (128 << 10) if local == TEMP_OBJECT else store_limit(local)
                assert limit is not None, name
                source_files[name] = limit
        assert sum(bundle.getinfo(name).file_size for name in source_files) <= 4 << 20
        limits = {"input.json": 128 << 10, **{name: 4 << 20 for name in ARCHIVES},
                  **{name: 12 << 20 for name in ASSETS}, **source_files}
        selected = {}
        for name, limit in limits.items():
            data = read_member(bundle, bundle.getinfo(name), limit)
            assert sha256(data).hexdigest() == hashes[name], name
            if name not in ASSETS:
                selected[name] = data
        fixture = json.loads(selected["input.json"])
        inventory = fixture["input_inventory_sha256"]
        assert set(source_files) == {STORE_PREFIX + name for name in inventory}
        assert {"HEAD", "LOCK", TEMP_OBJECT} <= inventory.keys()
        assert selected[STORE_PREFIX + "LOCK"] == b""
        for name, expected in inventory.items():
            assert sha256(selected[STORE_PREFIX + name]).hexdigest() == expected, name
        return manifest, metadata, fixture, selected


def validate_receipt(files, manifest, metadata):
    receipt = json.loads(files["receipt.json"].decode("utf-8-sig"))
    log = files["run.log"].decode("utf-8-sig").splitlines()
    if receipt.get("status") != "passed" or log[:1] != ["Probe exit code: 0"]:
        raise ValueError((log[:1], receipt.get("checks"), receipt.get("error")))
    assert (receipt["schema_version"], receipt["job"]) == (1, "phase5-sync-compaction-native")
    assert receipt["manifest_sha256"] == sha256(manifest).hexdigest()
    assert receipt["binaries"] == {name: metadata["files"][name] for name in ASSETS}
    assert receipt["checks"] == list(CHECKS) and receipt["source_unchanged"] is True
    env = receipt["environment"]
    assert (env["system"], env["machine"].upper(), env["bits"], env["process_machine"],
            env["native_machine"]) == ("Windows", "AMD64", 64, "0x0000", "0x8664")
    assert env["wine"] is False and (env["filesystem"], env["drive_type"]) == ("NTFS", 3)
    assert matches_windows_test_address(env)
    assert receipt["races"]["output_exits"] == [0, 7]
    assert receipt["rejected"] == REJECTIONS
    assert type(receipt["elapsed_ms"]) in (int, float) and math.isfinite(receipt["elapsed_ms"])
    assert receipt["elapsed_ms"] >= 0
    compacted = receipt["compaction"]
    append = receipt["append"]
    assert append["objects_written"] == 1 and append["bytes_written"] > 0
    assert receipt["concurrent_writer"] == {
        "staged_manifest": append["manifest"], "staged_objects": 1,
        "compaction": {**compacted, "omitted_objects": compacted["omitted_objects"] + 1,
                       "omitted_bytes": compacted["omitted_bytes"] + append["bytes_written"]},
        "committed_after_compaction": True,
    }
    return receipt


def verify_exchange(cli, stage, fixture, inputs, files, receipt):
    input_store = stage / "source-store"
    (input_store / "objects").mkdir(parents=True)
    # Only kit objects in the validated fixture inventory are written into the private worktree.
    for name in fixture["input_inventory_sha256"]:
        (input_store / name).write_bytes(inputs[STORE_PREFIX + name])

    revisions = fixture["revisions"]
    assert [revision["path"] for revision in revisions] == list(ARCHIVES)
    expected = [{"revision": index, "manifest": old["manifest"],
                 "archive_bytes": old["bytes"], "sha256": old["sha256"]}
                for index, old in enumerate(revisions, 1)]
    assert all(HASH.fullmatch(revision["manifest"]) for revision in expected)
    assert receipt["restored"] == expected
    head = expected[-1]["manifest"]
    assert inputs[STORE_PREFIX + "HEAD"] == (head + "\n").encode("ascii")
    oracle = {"schema_version": 1, "manifest": head, "revisions": len(revisions),
              "objects_written": fixture["retained_objects"], "bytes_written": fixture["retained_bytes"],
              "omitted_objects": fixture["orphan"]["objects"], "omitted_bytes": fixture["orphan"]["bytes"],
              "ignored_entries": 1}
    control = stage / "macos-control"
    assert compact(cli, input_store, control) == receipt["compaction"] == oracle
    for name in fixture["input_inventory_sha256"]:
        assert (input_store / name).read_bytes() == inputs[STORE_PREFIX + name], name

    returned = stage / "windows-store"
    inventory = materialize_store(files, "store/", returned)
    assert {path.relative_to(control).as_posix() for path in control.rglob("*") if path.is_file()} == inventory.keys()
    assert all((control / name).read_bytes() == data for name, data in inventory.items())
    assert len(inventory) == oracle["objects_written"] + 2
    assert sum(len(data) for name, data in inventory.items() if name.startswith("objects/")) == oracle["bytes_written"]
    assert "objects/" + fixture["orphan"]["manifest"] not in inventory

    for name, revision in zip(ARCHIVES, expected, strict=True):
        original = inputs[name]
        assert len(original) == revision["archive_bytes"] and sha256(original).hexdigest() == revision["sha256"]
        output = stage / name
        pulled = cli_json(cli, "sync", "pull", returned, "--manifest", revision["manifest"], "--output", output)
        assert pulled == {"schema_version": 1, **{field: revision[field] for field in
                                                   ("manifest", "revision", "archive_bytes")}}
        assert output.read_bytes() == original
        full(cli, output)

    # The previous Windows CLI appended the same authenticated Basic archive.
    append = cli_json(cli, "sync", "push", control, stage / ARCHIVES[0], "--expect", head)
    assert append == receipt["append"] and append["revision"] == 4
    restored_update = stage / "revision-4.aiarc"
    update = cli_json(cli, "sync", "pull", control, "--output", restored_update)
    assert update == {"schema_version": 1, **{field: append[field] for field in
                                               ("manifest", "revision", "archive_bytes")}}
    assert restored_update.read_bytes() == inputs[ARCHIVES[0]]
    full(cli, restored_update)
    return {"same_store_bytes": True, "macos_compaction": oracle,
            "macos_restores": expected, "macos_append": append}


def check(returned, kit, cli):
    raw = read_regular(returned, 10 << 20)
    media = read_regular(kit, 32 << 20)
    files = returned_files(raw)
    assert all(name in CONTROL_LIMITS or name.startswith("store/") for name in files)
    manifest, metadata, fixture, inputs = kit_inputs(media)
    receipt = validate_receipt(files, manifest, metadata)
    assert receipt["compaction"] == metadata["expected_compaction"]
    mac_sha = digest(cli)
    assert mac_sha == metadata["macos_cli_sha256"]
    with tempfile.TemporaryDirectory(prefix="sync-compaction-return-") as directory:
        exchange = verify_exchange(cli, Path(directory).resolve(), fixture, inputs, files, receipt)
    return {"schema_version": 1, "status": "validated", "kit_sha256": sha256(media).hexdigest(),
            "return_sha256": sha256(raw).hexdigest(), "macos_cli_sha256": mac_sha,
            "windows_receipt_sha256": sha256(files["receipt.json"]).hexdigest(),
            "windows_native_receipt": receipt, "windows_to_macos": exchange}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("returned", type=Path)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--mac-cli", type=Path, default=ROOT / "target/release/aiarc")
    parser.add_argument("--json", type=Path, help="write verified results at a new path")
    args = parser.parse_args()
    if not __debug__ or sys.platform != "darwin":
        parser.error("run on macOS with Python assertions enabled")
    result = check(args.returned, args.kit, args.mac_cli.resolve(strict=True))
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
