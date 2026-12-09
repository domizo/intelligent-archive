"""Generate synthetic H.264 fixtures for video search using local FFmpeg."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import subprocess

from image_search_corpus import MTIME, SCENES, SIZE, Raster, render


SEED = 329617
FPS = 4
SCENE_SECONDS = 2
VIDEO_LAYOUTS = (
    ("mp4", ("skyline", "sailboat", "mountains")),
    ("mov", ("orchard", "mountains", "flower")),
)
QUERY_VARIATIONS = ("geometry", "brightness", "occlusion")


def encode(ffmpeg, destination, frames):
    subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
            "-protocol_whitelist", "pipe", "-f", "rawvideo", "-pixel_format", "rgb24",
            "-video_size", f"{SIZE}x{SIZE}", "-framerate", str(FPS), "-i", "pipe:0",
            "-map", "0:v:0", "-map_metadata", "-1", "-map_chapters", "-1",
            "-c:v", "libx264", "-profile:v", "baseline", "-pix_fmt", "yuv420p",
            "-threads:v", "1", "-crf", "18", "-flags:v", "+bitexact", "-fflags", "+bitexact",
            "-movflags", "+faststart", "-video_track_timescale", "4000", destination,
        ],
        input=frames, check=True, timeout=30,
    )


def generate(root, ffmpeg):
    root.mkdir(mode=0o700)
    root = root.resolve()
    source = root / "source"
    queries = root / "queries"
    source.mkdir()
    queries.mkdir()
    rng = random.Random(SEED)
    count = len(VIDEO_LAYOUTS) + len(SCENES) * len(QUERY_VARIATIONS)
    names = iter(rng.sample(range(100000, 1000000), count))
    manifest = {"schema_version": 1, "seed": SEED, "videos": [], "queries": []}

    for extension, families in VIDEO_LAYOUTS:
        destination = source / f"{next(names):06d}.{extension}"
        frames = bytearray()
        scenes = []
        for index, family in enumerate(families):
            canvas = Raster()
            SCENES[family](canvas, random.Random(rng.getrandbits(64)))
            frames.extend(canvas.pixels * (FPS * SCENE_SECONDS))
            start = index * SCENE_SECONDS * 1000
            scenes.append({"family": family, "start_ms": start, "end_ms": start + SCENE_SECONDS * 1000})
        encode(ffmpeg, destination, frames)
        manifest["videos"].append({
            "path": destination.name,
            "sha256": sha256(destination.read_bytes()).hexdigest(),
            "duration_ms": scenes[-1]["end_ms"],
            "scenes": scenes,
        })

    for family, scene in SCENES.items():
        for variation in QUERY_VARIATIONS:
            destination = queries / f"{next(names):06d}.png"
            data = render(scene, rng.getrandbits(64), variation)
            destination.write_bytes(data)
            manifest["queries"].append({
                "path": destination.name,
                "sha256": sha256(data).hexdigest(),
                "family": family,
                "variation": variation,
            })

    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    for path in sorted(root.rglob("*"), reverse=True):
        os.utime(path, (MTIME, MTIME))
    os.utime(root, (MTIME, MTIME))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new corpus directory")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="local FFmpeg with the libx264 encoder")
    args = parser.parse_args()
    generate(args.output, args.ffmpeg)


if __name__ == "__main__":
    main()
