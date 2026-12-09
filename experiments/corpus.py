"""Generate the public synthetic B01–B06 suite in a new directory."""

import io
import json
import os
import random
import struct
import zipfile
import zlib
from pathlib import Path

from blake3 import blake3

SEED = 77331
MTIME = 946684800


def png(random_source):
    def part(tag, payload):
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload))
        )

    pixels = b"".join(b"\0" + random_source.randbytes(3 * 384) for _ in range(384))
    header = struct.pack(">IIBBBBB", 384, 384, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + part(b"IHDR", header)
        + part(b"IDAT", zlib.compress(pixels))
        + part(b"IEND", b"")
    )


def generate(root):
    root.mkdir()
    rng = random.Random(SEED)

    def put(name, data):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    for i in range(256):
        put(
            f"B01/src/module_{i:04}.py",
            (
                f"def transform_{i}(value):\n    return value + {i}\n" * (1 + i % 11)
            ).encode(),
        )
    book = b"".join(
        f"{i:06x} {rng.getrandbits(64):016x} const position = origin * scale;\n".encode()
        for i in range(32768)
    )
    put("B02/v1/source.txt", book)
    put(
        "B02/v2/source.txt",
        b"// revision two\n" + book[:630000] + b"// local edit\n" + book[630000:],
    )
    docs = b"".join(
        (
            json.dumps({"id": i, "name": f"sample {i % 71}", "group": i % 15}) + "\n"
        ).encode()
        for i in range(12000)
    )
    put("B03/records.jsonl", docs)
    xml = (
        b"<document>"
        + b"".join(f"<p>paragraph {i}</p>".encode() for i in range(5000))
        + b"</document>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        info = zipfile.ZipInfo("document.xml", (2000, 1, 1, 0, 0, 0))
        z.writestr(info, xml, compress_type=zipfile.ZIP_DEFLATED)
    put("B03/document.zip", out.getvalue())
    put("B04/noisy.png", png(rng))
    put("B04/noisy2.png", png(rng))
    put(
        "B05/mesh.obj",
        b"".join(f"v {i} {i % 23} {i % 37}\n".encode() for i in range(45000)),
    )
    put("B05/material/prompt.txt", b"diffuse green glazed ceramic\n")
    put("B05/material/texture.png", png(rng))
    noise = rng.randbytes(2 * 1024 * 1024)
    put("B06/random.bin", noise)
    put("B06/duplicate.bin", noise)
    put("B06/shift.bin", b"offset!" + noise)
    put("B06/zero.bin", bytes(1024 * 1024))
    put("B06/empty.bin", b"")
    (root / "B06/empty_dir").mkdir()
    # Fix timestamps in ZIP/TAR baselines too.
    for path in sorted(root.rglob("*"), reverse=True) + [root]:
        os.utime(path, (MTIME, MTIME))


def manifest(root):
    result = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            raise ValueError("unexpected symlink")
        if path.is_dir():
            result[name] = None
        elif path.is_file():
            h = blake3()
            with path.open("rb") as f:
                for data in iter(lambda: f.read(1 << 20), b""):
                    h.update(data)
            result[name] = [path.stat().st_size, h.hexdigest()]
        else:
            raise ValueError("special file")
    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path)
    generate(parser.parse_args().new_directory)
