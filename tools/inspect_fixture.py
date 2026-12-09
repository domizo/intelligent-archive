"""Independent reference for the small Basic 0.1 golden vector (requires blake3).

The binary layout and CBOR below are assembled field by field without Rust
code. Use only on developer-owned fixtures. This is not a production reader.
"""
import argparse
import json
import struct
from hashlib import sha256
from pathlib import Path

from blake3 import blake3

RAW = b"hello\n"
HASH = blake3(RAW).digest()
META = (
    bytes.fromhex("83 01 82")
    # File 1 is the directory docs. Its permissions and timestamp are unknown.
    + bytes.fromhex("89 01 64") + b"docs" + bytes.fromhex("01 00 f6 f6 f6 f6 80")
    # File 2 has mode 0644, mtime -1 seconds plus 1 ns and one reference.
    + bytes.fromhex("89 02 6a") + b"docs/a.txt"
    + bytes.fromhex("00 06 19 01 a4 20 01 58 20") + HASH + bytes.fromhex("81 01")
    # Chunk 1 is a 6-byte raw record at absolute offset 64.
    + bytes.fromhex("81 86 01 58 20") + HASH + bytes.fromhex("06 18 40 06 00")
)
HEADER = struct.Struct("<8sHHIQQ32s")
FOOTER = struct.Struct("<8sHHIQQQQ32s16s")
SECTION = struct.Struct("<IIQQ32s8s")
HEADER_FIELDS = (b"AIARC\r\n\x1a", 0, 1, 64, 0, 0, bytes(32))


def build():
    directory = struct.pack("<II", 2, 0)
    directory += SECTION.pack(1, 3, 64, len(RAW), bytes(32), bytes(8))
    directory += SECTION.pack(2, 1, 70, len(META), blake3(META).digest(), bytes(8))
    offset = 70 + len(META)
    end = offset + len(directory) + FOOTER.size
    footer = FOOTER.pack(b"AIARCFTR", 0, 1, 96, offset, len(directory), end, 1,
                         blake3(directory).digest(), bytes(16))
    return HEADER.pack(*HEADER_FIELDS) + RAW + META + directory + footer


def require(condition, field):
    if not condition:
        raise ValueError("golden fixture mismatch: " + field)


def inspect(path):
    with path.open("rb") as stream:
        data = stream.read(65537)
    require(304 <= len(data) <= 65536, "fixture size")
    require(HEADER.unpack_from(data) == HEADER_FIELDS, "header")
    magic, major, minor, size, offset, length, end, gen, digest, reserved = FOOTER.unpack(data[-96:])
    require((magic, major, minor, size, end, gen, reserved) ==
            (b"AIARCFTR", 0, 1, 96, len(data), 1, bytes(16)), "footer")
    require(length == 136 and offset + length == end - size, "directory bounds")
    directory = data[offset:offset+length]
    require(blake3(directory).digest() == digest, "directory digest")
    require(struct.unpack_from("<II", directory) == (2, 0), "directory count")
    data_row, meta_row = SECTION.iter_unpack(directory[8:])
    require(data_row == (1, 3, 64, 6, bytes(32), bytes(8)), "DATA")
    require(meta_row == (2, 1, 70, len(META), blake3(META).digest(), bytes(8)), "METADATA")
    require(offset == 70+len(META) and data[70:offset] == META, "hand-encoded CBOR")
    require(data[64:70] == RAW and blake3(data[64:70]).digest() == HASH, "raw chunk")
    return dict(archive_bytes=len(data), sha256=sha256(data).hexdigest(),
                metadata_bytes=len(META), directory_offset=offset,
                files=["docs", "docs/a.txt"], file_blake3=HASH.hex())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--create", action="store_true", help="exclusively create the reference vector")
    args = parser.parse_args()
    if args.create:
        with args.path.open("xb") as dest:
            dest.write(build())
    print(json.dumps(inspect(args.path), indent=2))
