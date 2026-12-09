"""In-memory small-file placement experiment using independent Zstandard frames."""

from dataclasses import dataclass
from heapq import nsmallest
from pathlib import PurePosixPath

import zstandard as zstd
from blake3 import blake3


MAX_BLOCK_BYTES = 8 << 20
MAX_DICTIONARY_BYTES = 256 << 10
_EMPTY_DIGEST = blake3(b"").digest()


@dataclass(frozen=True)
class _Block:
    stored: bytes
    raw_bytes: int
    compressed: bool
    digest: bytes
    paths: tuple[str, ...]


@dataclass(frozen=True)
class _File:
    block: int
    offset: int
    size: int
    digest: bytes


def _sketch(data: bytes) -> tuple[bytes, ...]:
    """Return the four least hashes of up to 512 sliding 8-byte shingles."""
    width = 8
    if len(data) < 512 + width:
        regions = (data,)
    else:
        # Use four short regions to cover the whole file with bounded work.
        span = 128 + width - 1
        last = len(data) - span
        offsets = (0, last // 3, 2 * last // 3, last)
        regions = tuple(data[offset : offset + span] for offset in offsets)
    hashes = {
        blake3(region[i : i + width]).digest(length=8)
        for region in regions
        for i in range(max(1, len(region) - width + 1))
    }
    return tuple(nsmallest(4, hashes))


def _suffix(paths: list[str]) -> str:
    return PurePosixPath(paths[0]).suffix.casefold()


def _similarity_key(item: tuple[bytes, list[str]]) -> tuple[str, tuple[bytes, ...], str]:
    data, paths = item
    return _suffix(paths), _sketch(data), paths[0]


class Layout:
    """A manifest and isolated payload blocks, without a decoded block cache."""

    def __init__(
        self,
        files: dict[str, _File],
        blocks: tuple[_Block, ...],
        dictionary: bytes | None,
        dictionary_context: zstd.ZstdCompressionDict | None,
        block_size: int,
        unique_files: int,
    ):
        self._files = files
        self._blocks = blocks
        self._dictionary = dictionary
        self._dictionary_context = dictionary_context
        self._block_size = block_size
        self.data_bytes = sum(len(block.stored) for block in blocks)
        self.dictionary_bytes = len(dictionary) if dictionary is not None else 0
        self.block_count = len(blocks)
        self.unique_files = unique_files
        self.source_bytes = sum(file.size for file in files.values())

    def location(self, path: str) -> tuple[int, int, int]:
        """Return the block index, byte offset, and file size. Empty files use -1."""
        entry = self._files[path]
        return entry.block, entry.offset, entry.size

    def members(self, block_id: int) -> tuple[str, ...]:
        """List logical paths with data in this physical block, including aliases."""
        if not 0 <= block_id < self.block_count:
            raise IndexError("layout block index out of range")
        return self._blocks[block_id].paths

    def _decode(self, block: _Block, *, dictionary_loaded: bool) -> bytes:
        if not 0 < len(block.stored) <= block.raw_bytes <= self._block_size:
            raise ValueError("layout block exceeds its declared size or cap")
        raw = block.stored
        if block.compressed:
            if len(block.stored) >= block.raw_bytes:
                raise ValueError("layout block should have used raw fallback")
            try:
                frame = zstd.get_frame_parameters(block.stored)
                if (
                    frame.content_size != block.raw_bytes
                    or frame.window_size > self._block_size
                ):
                    raise ValueError("layout frame content size or window exceeds its bounds")
                dictionary = self._dictionary_context
                if self._dictionary is not None and not dictionary_loaded:
                    dictionary = zstd.ZstdCompressionDict(self._dictionary)
                decoder = zstd.ZstdDecompressor(
                    dict_data=dictionary, max_window_size=MAX_BLOCK_BYTES // 1024
                )
                raw = decoder.decompress(
                    block.stored,
                    max_output_size=block.raw_bytes,
                    allow_extra_data=False,
                )
            except zstd.ZstdError as error:
                raise ValueError("invalid Zstandard layout block") from error
        if len(raw) != block.raw_bytes or blake3(raw).digest() != block.digest:
            raise ValueError("layout block integrity failure")
        return raw

    @staticmethod
    def _file_data(entry: _File, raw: bytes) -> bytes:
        if not 0 <= entry.offset <= entry.offset + entry.size <= len(raw):
            raise ValueError("layout file range out of bounds")
        data = raw[entry.offset : entry.offset + entry.size]
        if blake3(data).digest() != entry.digest:
            raise ValueError("layout file integrity failure")
        return data

    def read(self, path: str, *, dictionary_loaded: bool = False) -> tuple[bytes, int, int]:
        """Return file bytes, stored bytes read, and full decoded block bytes.

        A cold read includes the dictionary only when reading a compressed block.
        Raw blocks still process the full block for integrity, and empty files cost zero.
        """
        entry = self._files[path]
        if entry.block == -1:
            if (entry.offset, entry.size, entry.digest) != (0, 0, _EMPTY_DIGEST):
                raise ValueError("invalid empty file reference")
            return b"", 0, 0
        if not 0 <= entry.block < self.block_count:
            raise ValueError("invalid file block reference")
        block = self._blocks[entry.block]
        raw = self._decode(block, dictionary_loaded=dictionary_loaded)
        dictionary_bytes = (
            self.dictionary_bytes if block.compressed and not dictionary_loaded else 0
        )
        return self._file_data(entry, raw), len(block.stored) + dictionary_bytes, len(raw)

    def verify(self) -> dict[str, int]:
        """Check all block and source-file digests, decoding each block once."""
        seen = set()
        for block_id, block in enumerate(self._blocks):
            raw = self._decode(block, dictionary_loaded=True)
            for path in block.paths:
                entry = self._files[path]
                if path in seen or entry.block != block_id:
                    raise ValueError("inconsistent layout block membership")
                self._file_data(entry, raw)
                seen.add(path)
        for path, entry in self._files.items():
            if entry.block == -1:
                self.read(path)
                seen.add(path)
        if len(seen) != len(self._files):
            raise ValueError("unreferenced layout path")
        return {
            "files": len(seen),
            "unique_files": self.unique_files,
            "block_count": self.block_count,
            "data_bytes": self.data_bytes,
            "dictionary_bytes": self.dictionary_bytes,
            "source_bytes": self.source_bytes,
        }


def build(
    files: dict[str, bytes],
    *,
    layout: str,
    block_size: int | None = None,
    dictionary: bytes | None = None,
) -> Layout:
    """Place exact-deduplicated files into new level-3 Zstandard or raw blocks."""
    if layout not in ("individual", "path", "suffix", "similarity"):
        raise ValueError("unknown small-file layout")
    if block_size is None and layout == "individual":
        block_size = MAX_BLOCK_BYTES
    if type(block_size) is not int or not 0 < block_size <= MAX_BLOCK_BYTES:
        raise ValueError("layout requires a positive bounded block size")
    if dictionary is not None and (
        not isinstance(dictionary, bytes) or not 0 < len(dictionary) <= MAX_DICTIONARY_BYTES
    ):
        raise ValueError("layout requires a nonempty bounded Zstandard dictionary")
    for path, data in files.items():
        if not isinstance(path, str) or not path or not isinstance(data, bytes):
            raise ValueError("layout inputs must be nonempty path strings and bytes")
        if len(data) > block_size:
            raise ValueError("source file exceeds the layout block cap")

    # Python's bytes keys still compare all bytes after a hash hit. Select the
    # lexically first path as the representative in every layout.
    aliases: dict[bytes, list[str]] = {}
    for path in sorted(files):
        aliases.setdefault(files[path], []).append(path)
    placement = list(aliases.items())
    if layout == "suffix":
        placement.sort(key=lambda item: _suffix(item[1]))
    elif layout == "similarity":
        placement.sort(key=_similarity_key)

    dictionary_context = zstd.ZstdCompressionDict(dictionary) if dictionary is not None else None
    compressor = zstd.ZstdCompressor(level=3, dict_data=dictionary_context)
    blocks: list[_Block] = []
    entries: dict[str, _File] = {}
    pending = bytearray()
    pending_paths: list[str] = []

    def flush() -> None:
        if not pending:
            return
        raw = bytes(pending)
        encoded = compressor.compress(raw)
        compressed = len(encoded) < len(raw)
        blocks.append(
            _Block(
                encoded if compressed else raw,
                len(raw),
                compressed,
                blake3(raw).digest(),
                tuple(pending_paths),
            )
        )
        pending.clear()
        pending_paths.clear()

    for data, paths in placement:
        if data:
            if layout == "individual" or len(pending) + len(data) > block_size:
                flush()
            entry = _File(len(blocks), len(pending), len(data), blake3(data).digest())
            pending.extend(data)
            pending_paths.extend(paths)
        else:
            entry = _File(-1, 0, 0, _EMPTY_DIGEST)
        entries.update((path, entry) for path in paths)
    flush()
    return Layout(entries, tuple(blocks), dictionary, dictionary_context, block_size, len(aliases))
