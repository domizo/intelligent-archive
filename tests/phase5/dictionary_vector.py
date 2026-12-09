"""Independently assemble the 0.1 Zstd dictionary vector (blake3, zstandard 0.25)."""
import argparse
from hashlib import sha256
import json
import struct
import sys
from pathlib import Path

from blake3 import blake3
import zstandard

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from inspect_fixture import FOOTER, HEADER, HEADER_FIELDS, SECTION  # noqa: E402

FIXTURE = ROOT / "fixtures/dictionary-0.1.aiarc"
FILES = {
    "dict-a.py": b"def transform_4(value):\n    return value + 4\n" * 5,
    "dict-b.py": b"def transform_6(value):\n    return value + 6\n" * 7,
    "plain.txt": b"standard independent Zstd frame\n" * 8,
    "raw.bin": bytes.fromhex("00 21 49 f1 b5 63"),
}


def train(samples):
    return zstandard.train_dictionary(4096, samples, threads=0)


def cbor_head(kind, number):
    prefix = kind << 5
    if number < 24:
        return bytes([prefix + number])
    for exponent in range(4):
        size = 2 ** exponent
        if number < 1 << (8 * size):
            return bytes([prefix + 24 + exponent]) + number.to_bytes(size, "big")
    raise ValueError("CBOR integer out of range")


def cbor(value):
    if value is None:
        return b"\xf6"
    if isinstance(value, int):
        return cbor_head(0, value)
    if isinstance(value, bytes):
        return cbor_head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode()
        return cbor_head(3, len(raw)) + raw
    if isinstance(value, (list, tuple)):
        return cbor_head(4, len(value)) + b"".join(map(cbor, value))
    raise TypeError(type(value))


def reference():
    dictionary = train([
        (f"def transform_{i}(value):\n    return value + {i}\n" * (1 + i % 11)).encode()
        for i in range(256, 1280)
    ])
    standard = zstandard.ZstdCompressor(level=3)
    trained = zstandard.ZstdCompressor(level=3, dict_data=dictionary)
    records = [
        (path, raw, compressor.compress(raw) if compressor else raw, codec)
        for (path, raw), (compressor, codec) in
        zip(FILES.items(), ((trained, 2), (trained, 2), (standard, 1), (None, 0)), strict=True)
    ]
    return dictionary, records


def build(dictionary, records, required=1, flags=1, dictionary_digest=None):
    offset = HEADER.size
    data, files, chunks = bytearray(), [], []
    for index, (path, raw, stored, codec) in enumerate(records, start=1):
        digest = blake3(raw).digest()
        files.append([index, path, 0, len(raw), None, None, None, digest, [index]])
        chunks.append([index, digest, len(raw), offset, len(stored), codec])
        data.extend(stored)
        offset += len(stored)
    metadata = cbor([1, files, chunks])
    dictionary_offset = offset + len(metadata)
    entries = [
        SECTION.pack(1, 3, HEADER.size, len(data), bytes(32), bytes(8)),
        SECTION.pack(2, 1, offset, len(metadata), blake3(metadata).digest(), bytes(8)),
    ]
    if dictionary is not None:
        digest = dictionary_digest or blake3(dictionary).digest()
        entries.append(SECTION.pack(0x400, flags, dictionary_offset, len(dictionary),
                                    digest, bytes(8)))
    dictionary = dictionary or b""
    directory_offset = dictionary_offset + len(dictionary)
    directory = struct.pack("<II", len(entries), 0) + b"".join(entries)
    end = directory_offset + len(directory) + FOOTER.size
    header = HEADER.pack(*HEADER_FIELDS[:4], required, *HEADER_FIELDS[5:])
    footer = FOOTER.pack(b"AIARCFTR", 0, 1, FOOTER.size, directory_offset, len(directory),
                         end, 1, blake3(directory).digest(), bytes(16))
    return header + data + metadata + dictionary + directory + footer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", action="store_true")
    args = parser.parse_args()
    dictionary, records = reference()
    content = build(dictionary.as_bytes(), records)
    if args.create:
        with FIXTURE.open("xb") as stream:
            stream.write(content)
    assert FIXTURE.read_bytes() == content
    for _, expected, stored, codec in records:
        if codec == 0:
            assert stored == expected
        else:
            parameters = zstandard.get_frame_parameters(stored)
            assert parameters.dict_id == (dictionary.dict_id() if codec == 2 else 0)
            decoder = zstandard.ZstdDecompressor(dict_data=dictionary if codec == 2 else None)
            assert decoder.decompress(stored, allow_extra_data=False) == expected
    print(json.dumps({
        "archive_bytes": len(content), "sha256": sha256(content).hexdigest(),
        "dictionary_bytes": len(dictionary.as_bytes()), "dictionary_id": dictionary.dict_id(),
        "files": {name: {"bytes": len(raw), "stored": len(stored), "codec": codec}
                  for name, raw, stored, codec in records},
    }, indent=2))


if __name__ == "__main__":
    main()
