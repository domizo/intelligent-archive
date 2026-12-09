"""Build local browser fixtures and capture expectations from the native CLI."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import runpy
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
sections = runpy.run_path(str(Path(__file__).with_name("range.py")))["sections"]
RAW_OFFSET = 12345
RAW_LENGTH = 4096
TEXT_OFFSET = 13
TEXT_LENGTH = 96
TEXT_PATH = "日本語.txt"


def prepare(cli, output):
    def run(*args, check=True):
        return subprocess.run([cli, *args], check=check, capture_output=True, timeout=90)

    def result(*args):
        return json.loads(run(*args, "--json").stdout)

    output.mkdir(parents=True)
    archive = output / "mixed.aiarc"
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        source = Path(tmp) / "original"
        source.mkdir()
        raw = random.Random(44001).randbytes(8 << 20)
        text = ("スケッチノート <b>plain text</b>\n" * 24000).encode()
        (source / "raw.bin").write_bytes(raw)
        (source / TEXT_PATH).write_bytes(text)
        (source / "empty.txt").touch()
        for file in source.iterdir():
            file.chmod(0o644)
            os.utime(file, (1700000000, 1700000000))
        result("pack", source, "--output", archive)
    overview = result("inspect", archive)
    assert overview["raw_chunks"] and overview["zstd_chunks"]
    first = result("list", archive, "--limit", "2")
    assert first["next_cursor"]
    second = result("list", archive, "--limit", "2", "--after", first["next_cursor"])
    cases = []
    for path, offset, length, expected in (
        ("raw.bin", RAW_OFFSET, RAW_LENGTH, raw[RAW_OFFSET:RAW_OFFSET + RAW_LENGTH]),
        (TEXT_PATH, TEXT_OFFSET, TEXT_LENGTH, text[TEXT_OFFSET:TEXT_OFFSET + TEXT_LENGTH]),
        ("empty.txt", 0, 0, b""),
    ):
        read = run("read", archive, "--path", path, "--offset", str(offset), "--length", str(length)).stdout
        assert read == expected
        cases.append(dict(path=path, offset=offset, length=length, hex=read.hex()))
    assert result("verify", archive, "--full")["verified"] == "full"
    corrupt = output / "damaged-data.aiarc"
    shutil.copyfile(archive, corrupt)
    start, _ = sections(corrupt.read_bytes())[1]
    with corrupt.open("r+b") as data:
        data.seek(start)
        byte = data.read(1)
        data.seek(start)
        data.write(bytes([byte[0] ^ 1]))
    assert result("verify", corrupt)["verified"] == "structure"
    assert run("verify", corrupt, "--full", check=False).returncode != 0
    (output / "invalid.aiarc").write_bytes(b"invalid local test archive")
    shutil.copyfile(ROOT / "fixtures/preview-1.aiarc", output / "preview-1.aiarc")
    for name in ("mixed.aiarc", "damaged-data.aiarc", "preview-1.aiarc"):
        path = output / name
        print(hashlib.sha256(path.read_bytes()).hexdigest(), name)
    (output / "reference.json").write_text(json.dumps(
        dict(overview=overview, pages=[first, second], ranges=cases, preview=result("inspect", output / "preview-1.aiarc")),
        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.cli.resolve(), args.output.resolve())
