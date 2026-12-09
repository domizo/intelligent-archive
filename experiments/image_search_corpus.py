"""Create independently drawn image-to-image search fixtures without dependencies."""

import argparse
from hashlib import sha256
import json
from math import isqrt
import os
from pathlib import Path
import random
import struct
import zlib


SEED = 182635
SIZE = 160
MTIME = 946684800
COLORS = {
    "paper": (234, 226, 201),
    "cream": (250, 240, 213),
    "ink": (34, 56, 66),
    "blue": (102, 154, 171),
    "green": (93, 127, 97),
    "rust": (176, 93, 70),
    "ochre": (221, 167, 86),
}


class Raster:
    """Small RGB canvas with integer drawing operations."""

    def __init__(self):
        self.pixels = bytearray(bytes(COLORS["paper"]) * SIZE * SIZE)

    def rect(self, left, top, right, bottom, color):
        left, right = max(0, left), min(SIZE, right)
        if right <= left:
            return
        row = bytes(COLORS[color]) * (right - left)
        for y in range(max(0, top), min(SIZE, bottom)):
            start = (y * SIZE + left) * 3
            self.pixels[start:start + len(row)] = row

    def disk(self, x, y, radius, color):
        for dy in range(-radius, radius + 1):
            width = isqrt(radius * radius - dy * dy)
            self.rect(x - width, y + dy, x + width + 1, y + dy + 1, color)

    def polygon(self, points, color):
        edges = tuple(zip(points, (*points[1:], points[0])))
        ys = [y for _, y in points]
        for y in range(max(0, min(ys)), min(SIZE, max(ys))):
            cuts = []
            for (x0, y0), (x1, y1) in edges:
                if min(y0, y1) <= y < max(y0, y1):
                    cuts.append(x0 + (y - y0) * (x1 - x0) // (y1 - y0))
            cuts.sort()
            for left, right in zip(cuts[::2], cuts[1::2]):
                self.rect(left, y, right, y + 1, color)

    def png(self):
        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

        stride = 3 * SIZE
        rows = b"".join(b"\x00" + self.pixels[y:y + stride] for y in range(0, len(self.pixels), stride))
        header = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b"")
        )


def mountains(canvas, rng):
    peak = rng.randrange(54, 76)
    rise = rng.randrange(29, 46)
    canvas.disk(rng.randrange(110, 128), 42, 16, "ochre")
    canvas.polygon([(0, 115), (peak, rise), (129, 115), (160, 115), (160, 160), (0, 160)], "blue")
    canvas.polygon([(peak - 18, rise + 25), (peak, rise), (peak + 24, rise + 28)], "cream")
    canvas.polygon([(0, 131), (36, 96), (102, 128), (130, 87), (160, 120), (160, 160), (0, 160)], "ink")


def skyline(canvas, rng):
    canvas.rect(0, 128, SIZE, SIZE, "ochre")
    for left in (13, 40, 67, 94, 121):
        top = rng.randrange(30, 95)
        canvas.rect(left, top, left + 23, 132, "ink")
        for y in range(top + 9, 123, 10):
            for x in (left + 5, left + 14):
                canvas.rect(x, y, x + 4, y + 5, "cream")


def orchard(canvas, rng):
    canvas.rect(0, 120, SIZE, SIZE, "green")
    for left, top in ((35, 78), (80, 60), (124, 81)):
        x, y = left + rng.randrange(-6, 7), top + rng.randrange(-7, 8)
        canvas.rect(x - 3, y, x + 4, 130, "ink")
        canvas.disk(x, y, rng.randrange(19, 25), "green")
        for dx, dy in ((-10, 4), (7, -7), (8, 9)):
            canvas.disk(x + dx, y + dy, 4, "rust")


def sailboat(canvas, rng):
    mast = rng.randrange(70, 90)
    top = rng.randrange(29, 49)
    canvas.rect(0, 110, SIZE, SIZE, "blue")
    for y in range(124, 154, 8):
        x = rng.randrange(10, 32)
        canvas.rect(x, y, x + 34, y + 2, "cream")
        canvas.rect(x + 83, y + 3, x + 114, y + 5, "cream")
    canvas.polygon([(mast - 3, top), (mast - 46, 105), (mast - 3, 105)], "rust")
    canvas.polygon([(mast + 4, top + 16), (mast + 4, 105), (mast + 38, 105)], "ochre")
    canvas.rect(mast, top, mast + 3, 116, "ink")
    canvas.polygon([(mast - 52, 110), (mast + 48, 110), (mast + 36, 121), (mast - 40, 121)], "ink")


def flower(canvas, rng):
    x, y = rng.randrange(70, 91), rng.randrange(53, 67)
    canvas.rect(x - 3, y, x + 4, 145, "green")
    canvas.polygon([(x, 118), (x - 37, 99), (x - 24, 123)], "green")
    canvas.polygon([(x, 129), (x + 36, 108), (x + 23, 132)], "green")
    for dx, dy in ((-20, -14), (0, -23), (20, -14), (20, 14), (0, 23), (-20, 14)):
        canvas.disk(x + dx, y + dy, rng.randrange(12, 17), "rust")
    canvas.disk(x, y, 13, "ochre")


SCENES = {
    "mountains": mountains,
    "skyline": skyline,
    "orchard": orchard,
    "sailboat": sailboat,
    "flower": flower,
}


def render(scene, seed, variation):
    canvas = Raster()
    scene(canvas, random.Random(seed))
    if variation == "brightness":
        canvas.pixels = canvas.pixels.translate(bytes(value * 4 // 5 for value in range(256)))
    if variation == "occlusion":
        canvas.rect(109, 98, 142, 127, "cream")
    return canvas.png()


def generate(root):
    root.mkdir()
    source = root / "source"
    queries = root / "queries"
    source.mkdir()
    queries.mkdir()
    rng = random.Random(SEED)
    names = iter(rng.sample(range(100000, 1000000), 32))

    def save(directory, content, extension):
        path = directory / f"{next(names):06d}.{extension}"
        path.write_bytes(content)
        return {"path": path.name, "sha256": sha256(content).hexdigest()}

    manifest = {"schema_version": 1, "seed": SEED, "references": [], "queries": []}
    for family, scene in SCENES.items():
        for _ in range(3):
            content = render(scene, rng.getrandbits(64), "none")
            manifest["references"].append({**save(source, content, "png"), "family": family})
        for variation in ("geometry", "brightness", "occlusion"):
            content = render(scene, rng.getrandbits(64), variation)
            manifest["queries"].append({
                **save(queries, content, "png"), "family": family, "variation": variation,
            })

    first = manifest["references"][0]
    duplicate = save(source, (source / first["path"]).read_bytes(), "png")
    manifest["duplicates"] = [{**duplicate, "family": first["family"], "of": first["path"]}]
    text = b"Synthetic non-image control for image retrieval.\n"
    manifest["non_images"] = [save(source, text, "txt")]
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    for path in sorted(root.rglob("*"), reverse=True):
        os.utime(path, (MTIME, MTIME))
    os.utime(root, (MTIME, MTIME))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new corpus directory")
    generate(parser.parse_args().output)


if __name__ == "__main__":
    main()
