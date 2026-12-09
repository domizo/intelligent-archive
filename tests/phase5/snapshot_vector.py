"""Build a fixed two-generation Snapshot 0.2 independently of the Rust code."""
import argparse
import json
import struct
import sys
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from blake3 import blake3


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from inspect_fixture import HEADER, HASH, META, RAW  # noqa: E402

FIXTURE = ROOT / "fixtures/snapshot-0.2.aiarc"
FRAME = struct.Struct("<8sQQQQQ32s16s")
DIRECTORY = struct.Struct("<8s32s32sQQQ")
FOOTER = struct.Struct("<8sQQQQ32s24s")
NEW_RAW = b"new\n"
NEW_HASH = blake3(NEW_RAW).digest()
NEW_META = (
    bytes.fromhex("83 01 83")
    + bytes.fromhex("89 01 64") + b"docs" + bytes.fromhex("01 00 f6 f6 f6 f6 80")
    + bytes.fromhex("89 02 6a") + b"docs/a.txt"
    + bytes.fromhex("00 06 19 01 a4 20 01 58 20") + HASH + bytes.fromhex("81 01")
    + bytes.fromhex("89 03 6a") + b"docs/b.txt"
    + bytes.fromhex("00 04 f6 f6 f6 58 20") + NEW_HASH + bytes.fromhex("81 02")
    + bytes.fromhex("82 86 01 58 20") + HASH + bytes.fromhex("06 18 40 06 00")
    + bytes.fromhex("86 02 58 20") + NEW_HASH + bytes.fromhex("04 18 46 04 00")
)


@dataclass(frozen=True)
class Layout:
    start: int
    data_start: int
    metadata_start: int
    map_start: int
    directory_start: int
    footer_start: int
    end: int


def frame(start, generation, parent_offset, parent_digest, data, metadata, physical_offsets):
    begin_data = start + FRAME.size
    begin_metadata = begin_data + len(data)
    begin_map = begin_metadata + len(metadata)
    encoded_map = struct.pack(f"<{len(physical_offsets)}Q", *physical_offsets)
    begin_directory = begin_map + len(encoded_map)
    begin_footer = begin_directory + DIRECTORY.size
    end = begin_footer + FOOTER.size
    header_fields = FRAME.pack(b"AIARCG02", generation, parent_offset, len(data), len(metadata),
                               len(physical_offsets), parent_digest, bytes(16))[:80]
    prefix = header_fields + blake3(header_fields).digest(length=16)
    directory = DIRECTORY.pack(b"AIARCD02", blake3(metadata).digest(), blake3(encoded_map).digest(),
                               begin_data, begin_metadata, begin_map)
    footer = FOOTER.pack(b"AIARCF02", start, begin_directory, end, generation,
                         blake3(prefix + directory).digest(), bytes(24))
    layout = Layout(start, begin_data, begin_metadata, begin_map, begin_directory, begin_footer, end)
    return prefix + data + metadata + encoded_map + directory + footer, footer, layout


def build():
    header = HEADER.pack(b"AIARC\r\n\x1a", 0, 2, 64, 0, 0, bytes(32))
    first, footer, first_layout = frame(64, 1, 0, bytes(32), RAW, META, [64 + FRAME.size])
    second, _, second_layout = frame(first_layout.end, 2, first_layout.footer_start,
                                     blake3(footer).digest(), NEW_RAW, NEW_META,
                                     [first_layout.data_start, first_layout.end + FRAME.size])
    return header + first + second, (first_layout, second_layout)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", action="store_true", help="exclusively create the vector")
    args = parser.parse_args()
    data, layouts = build()
    if args.create:
        with FIXTURE.open("xb") as file:
            file.write(data)
    if FIXTURE.read_bytes() != data:
        raise ValueError("Snapshot 0.2 fixture differs from the independent reconstruction")
    print(json.dumps({"bytes": len(data), "sha256": sha256(data).hexdigest(),
                      "frames": [asdict(layout) for layout in layouts]}, indent=2))
