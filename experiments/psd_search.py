"""Search visible layer names in archived PSD documents using a local index."""

import argparse
from contextlib import closing
from importlib.metadata import version
import io
import json
from pathlib import Path
import re
import sqlite3
import stat
import struct
import sys
import time
import unicodedata


MAX_PSD_BYTES = 8 << 20
MAX_INDEX_BYTES = 64 << 20
MAX_ARCHIVE_BYTES = 256 << 20
MAX_ENTRIES = 8192
MAX_CANDIDATES = 32
MAX_QUERIES = 32
MAX_RECORDS = 128
MAX_GROUP_DEPTH = 12
MAX_NAME_BYTES = 1024
MAX_SIDE = 4096
TOP_K = 5
HEADER = struct.Struct(">4sH6sHIIHH")
SECTION_LENGTH = struct.Struct(">I")
RECORD_COUNT = struct.Struct(">h")
WORD = re.compile(r"[^\W_]+")
JAPANESE_CHAR = re.compile(r"([\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\u3005\U00020000-\U000323af])")


class InvalidPsd(ValueError):
    """The input does not match the PSD profile of this experiment."""


class PsdLimit(ValueError):
    """The input exceeds the budget of the experiment."""


def elapsed_ms(start):
    return (time.monotonic() - start) * 1000


def check_time(deadline):
    if time.monotonic() >= deadline:
        raise ValueError("PSD search exceeded its processing deadline")


def fts_terms(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    # Adjacent Japanese characters are indexed separately. A quoted phrase
    # can match a substring. The token prefix reserves a distinct boundary
    # token for separating words in a layer name.
    return [" ".join(f"v{token}" for token in JAPANESE_CHAR.sub(r" \1 ", word).split())
            for word in WORD.findall(normalized)]


def match_expression(query):
    if len(query.encode()) > 512:
        raise ValueError("layer query exceeds 512 UTF-8 bytes")
    terms = fts_terms(query)
    if not terms or len(terms) > 32:
        raise ValueError("provide one to 32 words per layer query")
    return " AND ".join(f'"{term}"' for term in dict.fromkeys(terms))


def section_end(data, offset, limit):
    start = offset + SECTION_LENGTH.size
    if start > limit:
        raise InvalidPsd("missing PSD section length")
    end = start + SECTION_LENGTH.unpack_from(data, offset)[0]
    if end > limit:
        raise InvalidPsd("PSD section extends beyond its container")
    return end


def check_psd_envelope(data):
    if len(data) < HEADER.size:
        raise InvalidPsd("truncated PSD header")
    magic, revision, reserved, channels, height, width, depth, mode = HEADER.unpack_from(data)
    if (magic, revision, reserved, depth, mode) != (b"8BPS", 1, b"\0" * 6, 8, 3):
        raise InvalidPsd("expected standard 8-bit RGB PSD")
    if not (3 <= channels <= 4 and width and height):
        raise InvalidPsd("unsupported PSD canvas or channel count")
    if width > MAX_SIDE or height > MAX_SIDE:
        raise PsdLimit("PSD canvas exceeds 4096 pixels on a side")
    color_end = section_end(data, HEADER.size, len(data))
    resources_end = section_end(data, color_end, len(data))
    layers_start = resources_end + SECTION_LENGTH.size
    layers_end = section_end(data, resources_end, len(data))
    if layers_end + 2 > len(data):
        raise InvalidPsd("missing PSD composite compression header")
    if layers_start != layers_end:
        layer_info_end = section_end(data, layers_start, layers_end)
        count_start = layers_start + SECTION_LENGTH.size
        if count_start != layer_info_end:
            if count_start + RECORD_COUNT.size > layer_info_end:
                raise InvalidPsd("truncated PSD layer count")
            if abs(RECORD_COUNT.unpack_from(data, count_start)[0]) > MAX_RECORDS:
                raise PsdLimit("too many PSD layer records")


def leaf_layers(group, names=(), inherited_visibility=True):
    if len(names) > MAX_GROUP_DEPTH:
        raise PsdLimit("PSD group nesting limit")
    # psd-tools exposes layers from bottom to top. Visit the panel top first.
    for layer in reversed(group):
        name = layer.name
        if len(name.encode()) > MAX_NAME_BYTES:
            raise PsdLimit("PSD layer name exceeds 1024 UTF-8 bytes")
        path = (*names, name)
        visible = inherited_visibility and layer.visible
        if layer.is_group():
            yield from leaf_layers(layer, path, visible)
        else:
            details = {"name": name, "path": path, "kind": layer.kind}
            if layer.kind == "pixel":
                details["bounds"] = layer.bbox
            yield details, visible


def read_layers(data):
    from psd_tools import ParseLimitError, ParseLimits, PSDImage

    check_psd_envelope(data)
    limits = ParseLimits(max_read_bytes=MAX_PSD_BYTES, max_total_bytes=32 << 20,
                         max_objects=65_536, max_nesting_depth=16)
    try:
        document = PSDImage.open(io.BytesIO(data), parse_limits=limits, max_alloc_bytes=16 << 20)
        layers = list(leaf_layers(document))
    except ParseLimitError as error:
        raise PsdLimit("PSD structural parse budget") from error
    except PsdLimit:
        raise
    except (AssertionError, EOFError, IndexError, KeyError, OSError, OverflowError,
            ValueError, struct.error) as error:
        raise InvalidPsd("unable to read PSD layer metadata") from error
    if len(layers) > MAX_RECORDS:
        raise PsdLimit("too many PSD leaf layers")
    return layers


def archive_entries(archive, deadline):
    last = None
    count = 0
    while True:
        check_time(deadline)
        page = archive.list(after=last, limit=256)
        count += len(page["entries"])
        if count > MAX_ENTRIES:
            raise ValueError("PSD search exceeded its archive entry budget")
        yield from page["entries"]
        last = page["next_cursor"]
        if last is None:
            return


def index_documents(archive, deadline):
    coverage = dict(candidates=0, indexed=0, invalid=0, limited=0, visible_layers=0,
                    hidden_layers=0, original_bytes_read=0)
    rows = []
    for entry in archive_entries(archive, deadline):
        if entry["kind"] != "file" or not entry["path"].lower().endswith(".psd"):
            continue
        coverage["candidates"] += 1
        size = entry["size"]
        if (coverage["candidates"] > MAX_CANDIDATES or size > MAX_PSD_BYTES
                or size > MAX_INDEX_BYTES - coverage["original_bytes_read"]):
            coverage["limited"] += 1
            continue
        check_time(deadline)
        original = archive.read(entry["path"])
        coverage["original_bytes_read"] += len(original)
        try:
            layers = read_layers(original)
        except PsdLimit:
            coverage["limited"] += 1
            continue
        except InvalidPsd:
            coverage["invalid"] += 1
            continue
        coverage["indexed"] += 1
        locator = {"file_id": entry["id"], "path": entry["path"],
                   "source_digest": entry["content_digest"],
                   "locator": {"type": "byte_range", "start": 0, "end": size}}
        for index, (layer, visible) in enumerate(layers):
            if visible:
                coverage["visible_layers"] += 1
                rows.append({**locator, "layer": {**layer, "index": index}})
            else:
                coverage["hidden_layers"] += 1
    rows.sort(key=lambda row: (row["file_id"], row["layer"]["index"]))
    return coverage, rows


def search(database, rows, query, expression, deadline):
    check_time(deadline)
    start = time.monotonic()
    hits = database.execute(
        "SELECT rowid, bm25(layer_names) AS score FROM layer_names "
        "WHERE layer_names MATCH ? ORDER BY score, rowid LIMIT ?",
        (expression, TOP_K),
    )
    results = [{**rows[rowid - 1], "score": score} for rowid, score in hits]
    return {"query": query, "query_ms": elapsed_ms(start), "results": results}


def run(archive_path, queries):
    expressions = [match_expression(query) for query in queries]
    info = archive_path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("expected a regular archive of at most 256 MiB")

    import intelligent_archive as ia

    start = time.monotonic()
    deadline = start + 90
    backend = {"id": "psd-tools", "version": version("psd-tools"), "sqlite": sqlite3.sqlite_version}
    with (ia.open(archive_path) as archive, closing(sqlite3.connect(":memory:")) as database):
        database.execute("CREATE VIRTUAL TABLE layer_names USING fts5(name, tokenize='unicode61')")
        coverage, rows = index_documents(archive, deadline)
        database.executemany("INSERT INTO layer_names(rowid, name) VALUES (?, ?)",
                             ((i, " boundary ".join(fts_terms(row["layer"]["name"])))
                              for i, row in enumerate(rows, 1)))
        index_ms = elapsed_ms(start)
        results = [search(database, rows, query, expression, deadline)
                   for query, expression in zip(queries, expressions, strict=True)]
        archive.verify()
        check_time(deadline)
    return {"schema_version": 1, "backend": backend, "coverage": coverage,
            "index_ms": index_ms, "queries": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("queries", nargs="+")
    args = parser.parse_args()
    if len(args.queries) > MAX_QUERIES:
        parser.error("provide no more than 32 layer queries")
    try:
        report = run(args.archive, args.queries)
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError, ImportError, RuntimeError, sqlite3.Error) as error:
        print(f"psd-search: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
