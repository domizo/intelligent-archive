"""Exchange two-generation Snapshot 0.2 histories and verify both Basic 0.1 exports."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import tempfile

PRODUCERS = ("macos", "linux", "windows")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def expected(producer, generation):
    """None represents a directory. Times and permissions are OS-specific."""
    binary = bytes(range(256)) * 513 + b"\x00\xff"
    files = {
        "empty": None, "資料": None, "資料/binary.bin": binary, "duplicate.bin": binary,
        "empty.txt": b"", "producer.txt": (producer + "\n").encode(),
        "state.txt": f"{producer}:世代{generation}\n".encode(),
    }
    if generation == 1:
        files["removed.txt"] = f"removed in {producer} generation 2\n".encode()
    else:
        files["added.txt"] = f"{producer}:追加\n".encode()
    return files


def create_tree(folder, entries):
    folder.mkdir(parents=True)
    for name, data in sorted(entries.items()):
        path = folder / name
        if data is None:
            path.mkdir()
        else:
            with path.open("xb") as out:
                out.write(data)
            # t=2000 is representable on all three systems.
            os.utime(path, (946684800, 946684800))


def manifest(entries):
    return {
        "directories": sorted(name for name, data in entries.items() if data is None),
        "files": [{"path": name, "size": len(data), "sha256": sha256(data)}
                  for name, data in sorted(entries.items()) if data is not None],
    }


def write_json_new(path, value):
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=True, indent=2)
        file.write("\n")


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=True)
    references = {}
    for producer in PRODUCERS:
        references[producer] = {}
        for generation in (1, 2):
            name = f"gen{generation}"
            entries = expected(producer, generation)
            create_tree(folder / "reference" / producer / name, entries)
            references[producer][name] = manifest(entries)
    write_json_new(folder / "reference-manifest.json", references)


def invoke(cli, *args, code=0):
    result = subprocess.run([str(cli), *map(str, args)], capture_output=True, timeout=90)
    if result.returncode != code:
        raise ValueError(f"{cli.name} {args[0]}: exit {result.returncode}, expected {code}; "
                         f"{result.stderr.decode('utf-8', errors='replace')[:2048]}")
    return result.stdout


def read_json(cli, *args):
    return json.loads(invoke(cli, *args, "--json"))


def check_contents(cli, archive, folder, entries):
    invoke(cli, "extract", archive, "--output", folder)
    observed = {}
    for path in folder.rglob("*"):
        info = path.lstat()
        name = path.relative_to(folder).as_posix()
        if name not in entries:
            raise ValueError(f"unexpected extracted path {name!r}")
        if stat.S_ISDIR(info.st_mode) and entries[name] is None:
            observed[name] = None
        elif stat.S_ISREG(info.st_mode) and entries[name] is not None and info.st_size == len(entries[name]):
            observed[name] = path.read_bytes()
        else:
            raise ValueError(f"wrong entry type or size for {name!r}")
    if observed != entries:
        raise ValueError("restored paths or original bytes differ")
    if invoke(cli, "read", archive, "--path", "state.txt") != entries["state.txt"]:
        raise ValueError("generation-specific state.txt did not match")
    sample = entries["資料/binary.bin"][251:282]
    if invoke(cli, "read", archive, "--path", "資料/binary.bin", "--offset", 251, "--length", 31) != sample:
        raise ValueError("binary range did not match")
    return manifest(observed)


def build(cli, producer, history, work):
    for generation in (1, 2):
        folder = work / f"input-{generation}"
        create_tree(folder, expected(producer, generation))
        basic = work / f"native-{generation}.aiarc"
        invoke(cli, "pack", folder, "--output", basic)
        if generation == 1:
            invoke(cli, "snapshot", "create", basic, "--output", history)
        else:
            invoke(cli, "snapshot", "update", history, basic)


def verify(cli, old, producer, input_path, work):
    # Bound and snapshot the returned file before full verification or extraction.
    # The native CLI's normal policy accommodates much larger general archives.
    if not stat.S_ISREG(input_path.lstat().st_mode):
        raise ValueError("expected a regular archive")
    with input_path.open("rb") as stream:
        data = stream.read(2 * 1024 * 1024 + 1)
    if not 0 < len(data) <= 2 * 1024 * 1024:
        raise ValueError("exchange history exceeds its fixture size budget or is empty")
    archive = work / "received.aiarc"
    archive.write_bytes(data)
    listing = read_json(cli, "snapshot", "list", archive)
    records = listing["generations"]
    if (listing["format_version"] != "0.2" or listing["recovery_bytes"] != 0
            or [r["generation"] for r in records] != [1, 2]
            or records[-1]["committed_end"] != len(data)):
        raise ValueError("expected exactly two complete 0.2 generations")
    for number, record in enumerate(records, 1):
        originals = [b for b in expected(producer, number).values() if b is not None]
        if (record["logical_bytes"], record["logical_files"]) != (sum(map(len, originals)), len(originals)):
            raise ValueError(f"unexpected logical size or file count in generation {number}")
    if read_json(cli, "verify", archive, "--full")["verified"] != "full":
        raise ValueError("history did not verify fully")
    invoke(old, "verify", archive, code=4)
    latest = check_contents(cli, archive, work / "restored-latest", expected(producer, 2))
    exports = {}
    for generation in (1, 2):
        basic = work / f"export-{generation}.aiarc"
        selector = ("--generation", 1) if generation == 1 else ()
        invoke(cli, "snapshot", "export", archive, *selector, "--output", basic)
        if (read_json(old, "inspect", basic)["format_version"] != "0.1"
                or read_json(old, "verify", basic, "--full")["verified"] != "full"):
            raise ValueError("legacy reader did not accept Basic 0.1 export")
        tree = check_contents(old, basic, work / f"restored-{generation}", expected(producer, generation))
        exports[f"gen{generation}"] = {"sha256": sha256(basic.read_bytes()), "originals": tree}
    return {"schema_version": 1, "status": "passed", "producer": producer,
            "receiver": platform.system(), "receiver_arch": platform.machine(),
            "cli_sha256": sha256(cli.read_bytes()), "legacy_cli_sha256": sha256(old.read_bytes()),
            "history_sha256": sha256(data), "history_bytes": len(data),
            "generations": records, "recovery_bytes": 0, "latest_originals": latest,
            "exports": exports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    prep = commands.add_parser("prepare", help="write pre-materialized trees and expected manifests")
    prep.add_argument("folder", type=Path)
    for mode in ("create", "verify"):
        cmd = commands.add_parser(mode)
        cmd.add_argument("cli", type=Path)
        cmd.add_argument("legacy_cli", type=Path)
        cmd.add_argument("producer", choices=PRODUCERS)
        cmd.add_argument("archive", type=Path)
        cmd.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare(args.folder)
        return
    cli, old = (p.resolve(strict=True) for p in (args.cli, args.legacy_cli))
    archive = args.archive.absolute()
    with tempfile.TemporaryDirectory(prefix="aiarc-snapshot-exchange-") as tmp:
        work = Path(tmp).resolve()
        if args.mode == "create":
            native_producer = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}
            if native_producer.get(platform.system()) != args.producer:
                parser.error("create requires a producer matching the operating system")
            build(cli, args.producer, archive, work)
        result = verify(cli, old, args.producer, archive, work)
    write_json_new(args.receipt, result)
    print(f"{args.mode} OK, {args.producer} -> {result['receiver']}, "
          f"2 generations and legacy exports, SHA-256 {result['history_sha256']}")


if __name__ == "__main__":
    main()
