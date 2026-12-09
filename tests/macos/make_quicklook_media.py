"""Create a synthetic Basic archive for Finder Quick Look media checks."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
MTIME = 1_730_000_000


def run(tool, *arguments):
    return subprocess.run([tool, *arguments], check=True, capture_output=True, timeout=90).stdout


def encode(ffmpeg, *arguments):
    try:
        run(ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-n", *arguments)
    except subprocess.CalledProcessError as error:
        raise RuntimeError(error.stderr.decode(errors="replace")) from error


def encode_movie(ffmpeg, destination, faststart):
    flags = ("-movflags", "+faststart") if faststart else ()
    encode(
        ffmpeg,
        "-f", "lavfi", "-i", "testsrc2=size=960x540:rate=24:duration=24",
        "-f", "lavfi", "-i", "sine=frequency=523.25:sample_rate=48000:duration=24",
        "-vf", "hue=H=2*PI*floor(t/8)/3",
        "-map_metadata", "-1", "-map_chapters", "-1",
        "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-g", "48",
        "-threads:v", "1", "-flags:v", "+bitexact", "-fflags", "+bitexact",
        "-c:a", "aac", "-b:a", "96k", *flags, destination,
    )


def atom_order(path):
    content = path.read_bytes()
    atoms = []
    offset = 0
    while offset < len(content):
        length, tag = struct.unpack_from(">I4s", content, offset)
        if length < 8 or offset + length > len(content):
            raise ValueError(f"Unexpected fixture atom size in {path.name}")
        atoms.append(tag.decode("ascii"))
        offset += length
    return atoms


def media_files(source, ffmpeg, paged):
    png = source / ("049-Color-bars.png" if paged else "01-Color-bars.png")
    jpeg = source / ("050-Test-pattern.jpg" if paged else "02-Test-pattern.jpg")
    mp4 = source / ("097-Tail-metadata.mp4" if paged else "03-Tail-metadata.mp4")
    mov = source / ("098-Front-metadata.mov" if paged else "04-Front-metadata.mov")
    encode(ffmpeg, "-f", "lavfi", "-i", "testsrc=size=1800x1000", "-frames:v", "1", png)
    encode(ffmpeg, "-f", "lavfi", "-i", "testsrc2=size=1600x960", "-frames:v", "1", "-q:v", "2", jpeg)
    encode_movie(ffmpeg, mp4, faststart=False)
    encode_movie(ffmpeg, mov, faststart=True)
    notes = "099-Notes.txt" if paged else "05-Notes.txt"
    (source / notes).write_text("Finder Quick Look synthetic media fixture.\n", encoding="utf-8")
    if paged:
        for number in (*range(1, 49), *range(51, 97)):
            (source / f"{number:03d}-Filler.txt").write_text(f"Quick Look fixture row {number}.\n", encoding="utf-8")
    mp4_atoms, mov_atoms = atom_order(mp4), atom_order(mov)
    if not (mp4_atoms.index("mdat") < mp4_atoms.index("moov") and mov_atoms.index("moov") < mov_atoms.index("mdat")):
        raise ValueError("Expected both movie metadata layouts")
    return {
        png.name: {"pixels": [1800, 1000]},
        jpeg.name: {"pixels": [1600, 960]},
        mp4.name: {"duration_s": 24, "seek_s": 19, "atoms": mp4_atoms},
        mov.name: {"duration_s": 24, "seek_s": 19, "atoms": mov_atoms},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for fixture and receipt")
    parser.add_argument("--aiarc", type=Path, default=ROOT / "target/release/aiarc")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--paged", action="store_true", help="put images at entries 49–50 and videos at entries 97–98")
    args = parser.parse_args()

    args.output.mkdir(mode=0o700)
    finder = args.output / "finder"
    finder.mkdir()
    archive = finder / ("Basic-Paged-Media.aiarc" if args.paged else "Basic-Media.aiarc")
    with tempfile.TemporaryDirectory(prefix="aiarc-quicklook-source-") as staging:
        source = Path(staging)
        media = media_files(source, args.ffmpeg, args.paged)
        for path in source.iterdir():
            os.utime(path, (MTIME, MTIME))
        run(args.aiarc, "pack", "--output", archive, source.resolve())
        overview = json.loads(run(args.aiarc, "inspect", archive, "--json"))
        if overview["profile"] != "Basic" or overview["has_preview"]:
            raise ValueError("Expected a legacy-compatible Basic archive without a preview section")
        for path in sorted(source.iterdir()):
            original = path.read_bytes()
            if run(args.aiarc, "read", "--path", path.name, archive) != original:
                raise ValueError(f"Failed archive round-trip for {path.name}")
            details = media.setdefault(path.name, {})
            details.update(size_bytes=len(original), sha256=sha256(original).hexdigest())
    receipt = {
        "format_version": overview["format_version"],
        "profile": overview["profile"],
        "has_preview": overview["has_preview"],
        "sha256": sha256(archive.read_bytes()).hexdigest(),
        "archive_size_bytes": archive.stat().st_size,
        "entries": media,
    }
    (args.output / "fixture.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(archive.resolve())


if __name__ == "__main__":
    main()
