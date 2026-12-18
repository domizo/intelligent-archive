"""Validate the offline NTFS receipt and independently replay the exchange on macOS."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import stat
import sys
import tempfile
import zipfile

from compaction import ROOT, cli_json, digest, full, listing, succeeds
from delta_sync import HASH, verify_push
from windows_delta_sync_probe import ASSETS, CHECKS, windows_originals

sys.path.insert(0, str(ROOT / "tests/windows"))
from check_return import read_regular  # noqa: E402
from phase3_probe import matches_windows_test_address  # noqa: E402


def matches_kit_input(name, data, expected):
    if data == expected:
        return True
    # Earlier fixed kits contain the original probe with a local test address.
    # The developer's archived probe remains available for exact comparison.
    original = ROOT / "docs/internal/originals/tests/windows/phase3_probe.py"
    return name == "phase3_probe.py" and original.is_file() and data == read_regular(original, 128 << 10)


ARCHIVE_BYTES = 4 << 20
CONTROL_LIMITS = {"receipt.json": 128 << 10, "run.log": 128 << 10}
BOOTSTRAP_LIMITS = {"macos.aiarc": ARCHIVE_BYTES, "manifest.json": 128 << 10,
                    **{name: 12 << 20 for name in ASSETS}}
FAULT_EXITS = {"existing_output": 7, "existing_store": 7, "junction_store": 7,
               "junction_output_parent": 7, "junction_objects": 7, "missing_object": 5,
               "corrupted_object": 3, "corrupted_manifest": 3}


def store_limit(name):
    if name == "HEAD":
        return 65
    if name == "LOCK":
        return 0
    if name.startswith("objects/") and HASH.fullmatch(name.removeprefix("objects/")):
        return 1 << 20
    return None


def read_member(bundle, entry, limit):
    mode = stat.S_IFMT(entry.external_attr >> 16)
    if (mode not in (0, stat.S_IFREG) or entry.flag_bits & 1 or not 0 <= entry.file_size <= limit
            or entry.external_attr & (stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT)
            or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
        raise ValueError(f"unsupported ZIP member: {entry.orig_filename!r}")
    with bundle.open(entry) as stream:
        data = stream.read(limit + 1)
    if len(data) != entry.file_size:
        raise ValueError(f"ZIP size mismatch: {entry.orig_filename!r}")
    return data


def returned_files(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        if len(entries) > 128 or sum(entry.file_size for entry in entries) > 8 << 20:
            raise ValueError("return exceeds the synthetic exchange budget")
        selected = {}
        seen = set()
        roots = set()
        for entry in entries:
            path = entry.orig_filename.replace("\\", "/")
            if path.casefold() in seen:
                raise ValueError(f"duplicate ZIP member: {path!r}")
            seen.add(path.casefold())
            wrapped = path.startswith("results/")
            name = path.removeprefix("results/")
            roots.add(wrapped)
            if path.endswith("/"):
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if (name not in ("", "store/", "store/objects/")
                        or (not name and path != "results/") or entry.file_size
                        or mode not in (0, stat.S_IFDIR)
                        or entry.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    raise ValueError(f"unexpected ZIP directory: {path!r}")
                continue
            limit = CONTROL_LIMITS.get(name)
            if name == "windows.aiarc":
                limit = ARCHIVE_BYTES
            if name.startswith("store/"):
                limit = store_limit(name.removeprefix("store/"))
            if limit is None:
                raise ValueError(f"unexpected ZIP member: {path!r}")
            selected[name] = read_member(bundle, entry, limit)
        if len(roots) != 1 or not CONTROL_LIMITS.keys() <= selected.keys():
            raise ValueError("receipt and artifacts must share a ZIP root")
        return selected


def kit_inputs(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        names = [entry.orig_filename for entry in entries]
        if len(names) > 128 or len(set(names)) != len(names):
            raise ValueError("unexpected kit member inventory")
        manifest = read_member(bundle, bundle.getinfo("manifest.json"), BOOTSTRAP_LIMITS["manifest.json"])
        metadata = json.loads(manifest)
        assert (metadata["schema_version"], metadata["target"]) == (1, "x86_64-pc-windows-gnullvm")
        hashes = metadata["files"]
        assert set(names) == {"manifest.json", *hashes}
        expected = {name: BOOTSTRAP_LIMITS[name] for name in ("macos.aiarc", *ASSETS)}
        store = {name: store_limit(name.removeprefix("mac-store/")) for name in hashes
                 if name.startswith("mac-store/")}
        assert all(limit is not None for limit in store.values())
        assert {"mac-store/HEAD", "mac-store/LOCK"} <= store.keys()
        assert sum(bundle.getinfo(name).file_size for name in store) <= ARCHIVE_BYTES
        inputs = {}
        for name, limit in (expected | store).items():
            data = read_member(bundle, bundle.getinfo(name), limit)
            assert sha256(data).hexdigest() == hashes[name], name
            if name not in ASSETS:
                inputs[name] = data
        return manifest, metadata, inputs


def validate_receipt(files, manifest, metadata):
    receipt = json.loads(files["receipt.json"].decode("utf-8-sig"))
    log = files["run.log"].decode("utf-8-sig").splitlines()
    if receipt.get("status") != "passed" or log[:1] != ["Probe exit code: 0"]:
        raise ValueError((log[:1], receipt.get("checks"), receipt.get("error")))
    assert (receipt["schema_version"], receipt["job"]) == (1, "phase5-delta-sync-native")
    assert receipt["manifest_sha256"] == sha256(manifest).hexdigest()
    assert receipt["checks"] == list(CHECKS)
    assert receipt["binaries"] == {name: metadata["files"][name] for name in ASSETS}
    env = receipt["environment"]
    assert (env["system"], env["bits"], env["process_machine"], env["native_machine"]) == (
        "Windows", 64, "0x0000", "0x8664")
    assert env["wine"] is False and (env["filesystem"], env["drive_type"]) == ("NTFS", 3)
    assert matches_windows_test_address(env)
    assert all(receipt["races"][name] == [0, 7] for name in ("writer_exits", "reader_exits"))
    assert receipt["faults"] == FAULT_EXITS

    exchange = receipt["exchange"]
    initial = metadata["initial_push"]
    assert exchange["initial_manifest"] == initial["manifest"]
    assert exchange["initial_pull"]["archive_bytes"] == initial["archive_bytes"]
    update = exchange["push"]
    interruption = receipt["interruption"]
    retry = interruption["retry"]
    assert type(interruption["process_exit"]) is int and interruption["process_exit"] != 0
    assert interruption["objects_staged"] == update["objects_written"] > 0
    assert interruption["head_unchanged_before_retry"] is True
    assert interruption["uncommitted_manifest_rejected"] is True
    assert all(retry[key] == update[key] for key in (
        "manifest", "previous_manifest", "revision", "archive_bytes", "schema_version"))
    assert retry["objects_written"] == retry["bytes_written"] == 0
    assert retry["objects_reused"] == update["objects_written"] + update["objects_reused"]
    return receipt


def materialize_store(files, prefix, target):
    items = {name.removeprefix(prefix): data for name, data in files.items() if name.startswith(prefix)}
    assert {"HEAD", "LOCK"} < items.keys() and items["LOCK"] == b""
    (target / "objects").mkdir(parents=True)
    for name, data in items.items():
        assert store_limit(name) is not None, name
        (target / name).write_bytes(data)
    return items


def verify_exchange(cli, stage, inputs, files, exchange):
    initial, windows = stage / "macos.aiarc", stage / "windows.aiarc"
    initial.write_bytes(inputs["macos.aiarc"])
    windows.write_bytes(files["windows.aiarc"])
    assert digest(initial) == exchange["initial_archive_sha256"]
    assert digest(windows) == exchange["windows_archive_sha256"]

    expected = windows_originals()
    inspection = cli_json(cli, "inspect", windows)
    assert inspection["profile"] == "Basic" and inspection["format_version"] == "0.1"
    assert inspection["entry_count"] == len(expected)
    assert inspection["logical_size"] == sum(len(data) for data in expected.values() if data is not None)
    assert {row["path"]: row["kind"] for row in listing(cli, windows)} == {
        name: ("directory" if data is None else "file") for name, data in expected.items()}
    for name, data in expected.items():
        if data is not None:
            assert succeeds(cli, "read", windows, "--path", name) == data, name

    replay = stage / "macos-control"
    materialize_store(inputs, "mac-store/", replay)
    old = cli_json(cli, "sync", "head", replay)["manifest"]
    assert old == exchange["initial_manifest"] and HASH.fullmatch(old)
    assert exchange["initial_pull"] == exchange["pull_prior"] == {
        "schema_version": 1, "revision": 1, "manifest": old, "archive_bytes": initial.stat().st_size}
    mac_update = cli_json(cli, "sync", "push", replay, windows, "--expect", old)
    verify_push(mac_update, old, windows.stat().st_size)
    assert mac_update == exchange["push"] and mac_update["revision"] == 2
    assert mac_update["objects_reused"] > 0 and 0 < mac_update["bytes_written"] < windows.stat().st_size

    returned = stage / "windows-store"
    store = materialize_store(files, "store/", returned)
    replay_paths = {path.relative_to(replay).as_posix() for path in replay.rglob("*") if path.is_file()}
    assert store.keys() == replay_paths
    assert all((replay / name).read_bytes() == data for name, data in store.items())
    current = stage / "current.aiarc"
    historical = stage / "historical.aiarc"
    pulls = (cli_json(cli, "sync", "pull", returned, "--output", current),
             cli_json(cli, "sync", "pull", returned, "--output", historical, "--manifest", old))
    assert pulls == (exchange["pull_current"], exchange["pull_prior"])
    assert pulls[0]["manifest"] == mac_update["manifest"] and pulls[0]["revision"] == 2
    assert current.read_bytes() == windows.read_bytes() and historical.read_bytes() == initial.read_bytes()
    full(cli, current)
    full(cli, historical)
    return {"same_manifest_transfer_and_store_bytes": True, "macos_replay": mac_update,
            "macos_pull_current": pulls[0], "macos_pull_prior": pulls[1],
            "windows_originals_matched": sum(data is not None for data in expected.values())}


def check(returned, kit, cli):
    raw = read_regular(returned, 10 << 20)
    kit_bytes = read_regular(kit, 32 << 20)
    files = returned_files(raw)
    manifest, metadata, inputs = kit_inputs(kit_bytes)
    receipt = validate_receipt(files, manifest, metadata)
    mac_sha = digest(cli)
    assert mac_sha == metadata["macos_cli_sha256"]
    with tempfile.TemporaryDirectory(prefix="delta-sync-return-") as directory:
        exchange = verify_exchange(cli, Path(directory).resolve(), inputs, files, receipt["exchange"])
    return {"schema_version": 1, "status": "validated", "kit_sha256": sha256(kit_bytes).hexdigest(),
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
