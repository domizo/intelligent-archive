"""Create a Basic archive with a synthetic three-page PDF and defensive test inputs."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile

from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.pdfgen import canvas


ROOT = Path(__file__).resolve().parents[2]
MTIME = 1_730_000_000

PAGES = (
    (600, 800, 0, "01 / INTRODUCTION", (0.83, 0.16, 0.20)),
    (840, 500, 90, "02 / LANDSCAPE", (0.12, 0.54, 0.27)),
    (640, 640, 0, "03 / LAST PAGE", (0.14, 0.30, 0.76)),
)


def draw_document(path, pages, *, password=None):
    drawing = canvas.Canvas(str(path), invariant=True, pageCompression=1, encrypt=password)
    drawing.setTitle("Intelligent Archive PDF preview fixture")
    drawing.setAuthor("Synthetic test fixture")
    for width, height, rotation, title, color in pages:
        drawing.setPageSize((width, height))
        drawing.setPageRotation(rotation)
        if rotation == 90:
            drawing.translate(height, 0)
            drawing.rotate(90)

        drawing.setFillColorRGB(0.13, 0.16, 0.22)
        drawing.setFont("Helvetica-Bold", 32)
        drawing.drawString(48, height - 90, title)
        drawing.setFont("Helvetica", 16)
        drawing.drawString(48, height - 121, "PDF page preview from an existing Basic archive")
        drawing.setFillColorRGB(*color)
        drawing.rect(48, height / 4, width - 96, height / 2, stroke=0, fill=1)
        drawing.setFillColorRGB(0.13, 0.16, 0.22)
        drawing.drawString(48, 48, "INTELLIGENT ARCHIVE / SYNTHETIC TEST DOCUMENT")
        drawing.showPage()
    drawing.save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for the archive and receipt")
    parser.add_argument("--aiarc", type=Path, default=ROOT / "target/release/aiarc")
    args = parser.parse_args()

    args.output.mkdir(mode=0o700)
    archive = args.output.resolve() / "Basic-PDF-Preview.aiarc"
    with tempfile.TemporaryDirectory(prefix="aiarc-pdf-fixture-") as staging:
        source = Path(staging).resolve()
        document = source / "001-Three-Pages.pdf"
        draw_document(document, PAGES)
        (source / "002-Notes.txt").write_text("Use the PDF page controls to change pages.\n", encoding="utf-8")
        (source / "003-Malformed.pdf").write_bytes(b"%PDF-1.4\nnot a PDF document\n")
        draw_document(source / "004-Locked.pdf", PAGES[:1], password=StandardEncryption("fixture-password"))
        with (source / "005-Oversized.pdf").open("wb") as oversized:
            oversized.write(document.read_bytes())
            oversized.truncate((32 << 20) + 1)
        for path in source.iterdir():
            os.utime(path, (MTIME, MTIME))
        subprocess.run([args.aiarc, "pack", "--output", archive, source], check=True, capture_output=True)

    overview = json.loads(subprocess.check_output([args.aiarc, "inspect", archive, "--json"]))
    if overview["profile"] != "Basic" or overview["has_preview"] or overview["entry_count"] != 5:
        raise ValueError("Expected a Basic archive with five entries and no embedded previews")
    receipt = {"format_version": overview["format_version"], "sha256": sha256(archive.read_bytes()).hexdigest()}
    (args.output / "fixture.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(archive)


if __name__ == "__main__":
    main()
