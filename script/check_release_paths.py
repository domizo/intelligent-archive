"""Check a release executable for local build paths and emit a SHA-256 receipt."""

import argparse
import hashlib
import json
from pathlib import Path
import re


ENCODINGS = ("utf-8", "utf-16-le", "utf-16-be")
HOME_PREFIXES = ("/Users/", "/home/", "/root/", "/.cargo/", "/.rustup/")
TEMP_PREFIXES = ("/tmp/", "/var/tmp/", "/var/folders/")
WINDOWS_BUILD_PATH = re.compile(
    r"(?:(?<![a-z0-9_])[a-z]:(?:/(?!/)|\\+)|\\{2}[a-z0-9_.-]+\\+)"
    r"(?:[a-z0-9_.$ -]+[/\\]+)+[a-z0-9_.$ -]+\.(?:rs|c|cc|cpp|h|hpp|toml|pdb|rlib)\b"
    r"|(?<![a-z0-9_])[a-z]:(?:/(?!/)|\\+)(?:windows[/\\]+)?temp[/\\]+",
    re.IGNORECASE | re.ASCII,
)


def absolute_prefix(value):
    path = value.replace("\\", "/").rstrip("/")
    if not path.startswith("/") and not re.match(r"^[A-Za-z]:/[^/]", path):
        raise argparse.ArgumentTypeError("expected an absolute path below the filesystem root")
    return path


def path_spellings(path):
    return {path, path.replace("/", "\\"), path.replace("/", "\\\\")}


def count_windows_build_paths(data, encoding):
    # Wide strings may start at either byte alignment inside a binary.
    offsets = (0,) if encoding == "utf-8" else (0, 1)
    return sum(
        1
        for offset in offsets
        for _ in WINDOWS_BUILD_PATH.finditer(data[offset:].decode(encoding, errors="replace"))
    )


def scan(data, prefixes):
    folded = data.lower()
    groups = {
        "home_directories": HOME_PREFIXES,
        "temporary_directories": TEMP_PREFIXES,
        "specified_build_prefixes": sorted(set(prefixes)),
    }
    checks = {group: {} for group in groups}
    checks["windows_build_paths"] = {}
    for encoding in ENCODINGS:
        for group, paths in groups.items():
            patterns = {form.encode(encoding).lower() for path in paths for form in path_spellings(path)}
            offsets = {match.start() for pattern in patterns for match in re.finditer(re.escape(pattern), folded)}
            checks[group][encoding] = len(offsets)
        checks["windows_build_paths"][encoding] = count_windows_build_paths(data, encoding)
    return {
        "schema_version": 1,
        "status": "failed" if any(count for group in checks.values() for count in group.values()) else "passed",
        "cli_sha256": hashlib.sha256(data).hexdigest(),
        "specified_build_prefixes": len(groups["specified_build_prefixes"]),
        "matches_by_rule_and_encoding": checks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--forbid", action="append", default=[], type=absolute_prefix,
                        help="absolute build prefix to check for, in addition to home and temp paths")
    parser.add_argument("--json", type=Path, help="write the receipt to a new file")
    args = parser.parse_args()
    try:
        receipt = scan(args.executable.read_bytes(), args.forbid)
        result = json.dumps(receipt, indent=2) + "\n"
        if args.json is not None:
            with args.json.open("x", encoding="utf-8") as output:
                output.write(result)
    except OSError as error:
        parser.error(str(error))
    print(result, end="")
    return int(receipt["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
