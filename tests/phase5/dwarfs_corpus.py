"""Generate deterministic DwarFS interoperability inputs with the Python standard library."""

import argparse
from hashlib import sha256, shake_256
import json
import os
from pathlib import Path


MTIME = 946_684_800
LARGE_FILE = "00-large.bin"
DIRECTORIES = ("資料", "資料/設計 メモ", "空のフォルダー")


def populate(output, special=None):
    """Create a new fixture directory and return its manifest."""
    output.mkdir(mode=0o700)
    source = output / "source"
    source.mkdir()
    entries = []
    for name in DIRECTORIES:
        (source / name).mkdir()
        entries.append({"path": name, "type": "directory", "size": 0, "sha256": None})

    large = shake_256(b"Intelligent Archive DwarFS interoperability corpus v1").digest(
        (1536 << 10) + 317
    )
    duplicate = "辞書圧縮と原本照合\nA repeatable synthetic payload.\n".encode("utf-8") * 1377
    payloads = {
        LARGE_FILE: large,
        "--名前のあるファイル.txt": b"A path beginning with two dashes.\n",
        "duplicate.txt": duplicate,
        "資料/設計 メモ/反復.txt": duplicate,
        "資料/設計 メモ/空.txt": b"",
        "資料/設計 メモ/相互運用.txt": "DwarFS / Intelligent Archive\n相互運用の検証\n".encode("utf-8"),
    }
    for name, content in payloads.items():
        path = source / name
        with path.open("xb") as target:
            target.write(content)
        path.chmod(0o644)
        entries.append({"path": name, "type": "file", "size": len(content),
                        "sha256": sha256(content).hexdigest()})

    if special is not None:
        name = f"special-{special}"
        path = source / name
        entry = {"path": name, "type": special, "size": 0, "sha256": None}
        if special == "symlink":
            path.symlink_to(LARGE_FILE)
            entry.update(link_target=LARGE_FILE, size=len(LARGE_FILE.encode("utf-8")))
        elif special == "hardlink":
            os.link(source / LARGE_FILE, path)
            entry.update(link_target=LARGE_FILE, size=len(large), sha256=sha256(large).hexdigest())
        else:
            os.mkfifo(path, 0o644)
            path.chmod(0o644)
        entries.append(entry)

    for path in source.rglob("*"):
        if path.is_dir():
            path.chmod(0o755)
        os.utime(path, (MTIME, MTIME), follow_symlinks=False)
    source.chmod(0o755)
    os.utime(source, (MTIME, MTIME))

    manifest = {"schema_version": 1, "timestamp": MTIME,
                "entries": sorted(entries, key=lambda row: row["path"])}
    with (output / "manifest.json").open("x", encoding="utf-8", newline="\n") as target:
        json.dump(manifest, target, ensure_ascii=False, indent=2)
        target.write("\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new fixture directory")
    parser.add_argument("--special", choices=("symlink", "fifo", "hardlink"),
                        help="include a single special entry for a separate fixture")
    args = parser.parse_args()
    try:
        populate(args.output, args.special)
    except (NotImplementedError, OSError) as error:
        parser.exit(1, f"dwarfs fixture: {error}\n")


if __name__ == "__main__":
    main()
