"""Create a Basic 0.1 archive with synthetic text and encoding edge cases."""

import argparse
import codecs
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
MTIME = 1_730_000_000


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for the Finder fixture and receipt")
    parser.add_argument("--aiarc", type=Path, default=ROOT / "target/release/aiarc")
    args = parser.parse_args()

    files = {
        "001-英日メモ.TXT": "アーカイブ内の日本語メモ\nRead directly from Basic.\n".encode(),
        **{f"{number:03d}-Filler.txt": f"Text fixture row {number}.\n".encode() for number in range(2, 49)},
        "049-続きのメモ.md": "# 49件目のメモ\nThis text is still inside the archive.\n".encode(),
        "050-Empty.txt": b"",
        "051-UTF8-BOM.csv": codecs.BOM_UTF8 + "言語,language\n日本語,Japanese\n".encode(),
        "052-UTF16-LE.log": codecs.BOM_UTF16_LE + "記録 – Text log 🙂\n".encode("utf-16-le"),
        "053-UTF16-BE.txt": codecs.BOM_UTF16_BE + "表示 – Big endian\n".encode("utf-16-be"),
        "054-Long.txt": b"a" * 65535 + "日本語 — Beyond preview.\n".encode(),
        "055-Binary.txt": b"binary\0data\n",
        "056-Malformed.txt": b"valid before\n\xc3\x28\nvalid after\n",
        "057-Markup.html": b"<script>this_is_literal()</script>\n",
        "058-UTF16-Long.txt": codecs.BOM_UTF16_LE + ("a" * 32766 + "🙂Beyond preview.\n").encode("utf-16-le"),
    }
    args.output.mkdir(mode=0o700)
    finder = args.output.resolve() / "finder"
    finder.mkdir()
    archive = finder / "Basic-Text-Preview.aiarc"
    with tempfile.TemporaryDirectory(prefix="aiarc-text-fixture-") as staging:
        source = Path(staging)
        for name, content in files.items():
            path = source / name
            path.write_bytes(content)
            os.utime(path, (MTIME, MTIME))
        subprocess.run([args.aiarc, "pack", source.resolve(), "--output", archive], check=True, capture_output=True)

    overview = json.loads(subprocess.check_output([args.aiarc, "inspect", archive, "--json"]))
    if overview["profile"] != "Basic" or overview["has_preview"] or overview["entry_count"] != len(files):
        raise ValueError("Expected a Basic archive without an embedded preview")
    receipt = {
        "format_version": overview["format_version"],
        "profile": overview["profile"],
        "entries": len(files),
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
    }
    (args.output / "fixture.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(archive)


if __name__ == "__main__":
    main()
