"""Build the annotated Preview 1 golden vector from the Basic golden vector's fields."""
import argparse
import struct
from pathlib import Path

from blake3 import blake3

from inspect_fixture import FOOTER, HASH, HEADER, HEADER_FIELDS, META, RAW, SECTION


def build():
    # An independently encoded text excerpt of bytes 0..6 of file 2, docs/a.txt.
    row = struct.pack("<Q32sBBBBH2xIIIII32s12x",
                      2, HASH, 0, 1, 1, 1, 1, 0, 0, 6, 0, 6, HASH)
    index = struct.pack("<8sII", b"IAPR0001", 1, len(row)) + row
    out = bytearray(HEADER.pack(*HEADER_FIELDS))
    directory = bytearray(struct.pack("<II", 4, 0))
    for kind, flags, stored in [(1, 3, RAW), (2, 1, META), (256, 0, index), (257, 0, RAW)]:
        digest = bytes(32) if kind == 1 else blake3(stored).digest()
        directory.extend(SECTION.pack(kind, flags, len(out), len(stored), digest, bytes(8)))
        out.extend(stored)
    end = len(out) + len(directory) + FOOTER.size
    footer = FOOTER.pack(b"AIARCFTR", 0, 1, 96, len(out), len(directory), end, 1,
                         blake3(directory).digest(), bytes(16))
    return out + directory + footer


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--create", action="store_true")
    args = parser.parse_args()
    reference = build()
    if args.create:
        with args.path.open("xb") as dest:
            dest.write(reference)
    with args.path.open("rb") as f:
        if f.read(len(reference) + 1) != reference:
            raise SystemExit("Preview vector differs")
    print(f"OK: {len(reference)} bytes")
