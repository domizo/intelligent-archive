"""Exchange locally generated AIARC image, text and embedding bundles via Lance."""

import argparse
import ctypes
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata

import lance
import pyarrow as pa


VERSION = 1
MAX_ORIGINALS = 1024
MAX_LIST_ENTRIES = 8192
MAX_SEGMENTS = 8192
MAX_FILE_BYTES = 16 << 20
MAX_ORIGINAL_BYTES = 64 << 20
MAX_BUNDLE_BYTES = 128 << 20
MAX_CONTEXT_BYTES = 64 << 20
MAX_VECTOR_BYTES = 16 << 20
TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".json", ".jsonl", ".log", ".csv", ".tsv"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
ORIGINALS = "originals.lance"
SEGMENTS = "segments.lance"
EMBEDDINGS = "embeddings.lance"
MANIFEST = "bundle.json"
MODEL_FIELDS = {"id", "revision", "dimension", "dtype", "metric", "normalization", "preprocessing", "license"}


def schema(fields):
    return pa.schema([pa.field(name, t, nullable=False) for name, t in fields])


ORIGINAL_SCHEMA = schema([
    ("file_id", pa.uint64()), ("path", pa.string()), ("source_digest", pa.binary(32)),
    ("kind", pa.string()), ("mime_type", pa.string()), ("start", pa.uint64()),
    ("end", pa.uint64()), ("payload", pa.large_binary()),
])
SEGMENT_SCHEMA = schema([
    ("file_id", pa.uint64()), ("segment_id", pa.string()), ("start", pa.uint64()),
    ("end", pa.uint64()), ("extractor_id", pa.string()), ("extractor_version", pa.string()),
    ("text", pa.string()),
])


def embedding_schema(model):
    return schema([("segment_id", pa.string()), ("values", pa.list_(pa.float32(), model["dimension"]))])


def local_path(value):
    if value.startswith(("//", "\\")) or "://" in value:
        raise ValueError("use a local filesystem path")
    return Path(value).absolute()


def new_output(value):
    path = local_path(value)
    target = path.parent.resolve(strict=True) / path.name
    if os.path.lexists(target):
        raise FileExistsError(f"output already exists: {path.name}")
    if not target.parent.is_dir():
        raise ValueError("output parent must be a directory")
    return target


def publish_directory(source, target):
    # Publish the complete Lance directory, with native collision protection.
    if os.name == "nt":
        os.rename(source, target)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    old, new = os.fsencode(source), os.fsencode(target)
    if sys.platform == "darwin":
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(old, new, 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = rename(-100, old, -100, new, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise ValueError("exclusive local directory publication is unavailable on this OS")
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), target.name)


def native(executable, *args, input_bytes=None):
    return subprocess.run(
        [executable, *args], input=input_bytes, capture_output=True, check=True, timeout=90,
    ).stdout


def list_archive(cli, archive):
    entries = []
    cursor = None
    while True:
        args = ["list", archive, "--limit", "200", "--json"]
        if cursor is not None:
            args.append(f"--after={cursor}")
        page = json.loads(native(cli, *args))
        entries.extend(page["entries"])
        if len(entries) > MAX_LIST_ENTRIES:
            raise ValueError("archive entry limit exceeded")
        if page["next_cursor"] is None:
            return entries
        if cursor is not None and cursor >= page["next_cursor"]:
            raise ValueError("archive list cursor did not advance")
        cursor = page["next_cursor"]


def source_stamp(archive):
    attrs = archive.lstat()
    if not stat.S_ISREG(attrs.st_mode):
        raise ValueError("source archive must be a regular file")
    return attrs.st_dev, attrs.st_ino, attrs.st_size, attrs.st_mtime_ns, attrs.st_ctime_ns


def classify(path, indexed=False):
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in IMAGE_TYPES:
        return "image", IMAGE_TYPES[suffix]
    if indexed or suffix in TEXT_SUFFIXES:
        return "text", "text/plain"
    return None


def path_parts(path):
    parts = path.split("/")
    if len(path.encode("utf-8")) > 4096 or len(parts) > 128:
        raise ValueError(f"archive path exceeds limits: {path!r}")
    for part in parts:
        if (part in {"", ".", ".."} or len(part.encode("utf-8")) > 255 or part.endswith((" ", "."))
                or any(c in '\\:<>"|?*' or unicodedata.category(c) == "Cc" for c in part)):
            raise ValueError(f"unsafe archive path: {path!r}")
        stem = part.split(".", 1)[0].rstrip(" ").upper()
        if stem in {"AUX", "CON", "NUL", "PRN", "CONIN$", "CONOUT$"} or re.fullmatch(r"(COM|LPT)[1-9¹²³]", stem):
            raise ValueError(f"reserved archive pathname: {path!r}")
    return parts


def byte_content(record):
    payload = record["payload"]
    if record["kind"] == "text":
        if "\0" in payload.decode("utf-8"):
            raise ValueError("NUL bytes in a text original")
    elif not payload.startswith({
        "image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff",
    }[record["mime_type"]]):
        raise ValueError("image signature and reported MIME type differ")


def original_map(rows, indexed_ids):
    if not 1 <= len(rows) <= MAX_ORIGINALS:
        raise ValueError("original row count outside limits")
    by_id = {}
    names = {}
    total = 0
    for row in rows:
        file_id, path, payload = row["file_id"], row["path"], row["payload"]
        if file_id == 0 or file_id in by_id:
            raise ValueError("duplicate or invalid original file ID")
        if not isinstance(payload, bytes) or not isinstance(row["source_digest"], bytes):
            raise ValueError("missing original bytes or BLAKE3 digest")
        parts = path_parts(path)
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            key = unicodedata.normalize("NFD", unicodedata.normalize("NFD", prefix).casefold())
            leaf = i == len(parts)
            stored = names.get(key)
            if stored is not None and (stored != (prefix, leaf) or leaf):
                raise ValueError(f"archive path collision: {path!r}")
            names[key] = (prefix, leaf)
        total += len(payload)
        if len(payload) > MAX_FILE_BYTES or total > MAX_ORIGINAL_BYTES:
            raise ValueError("original byte limits exceeded")
        if (row["start"], row["end"]) != (0, len(payload)) or len(row["source_digest"]) != 32:
            raise ValueError("invalid whole-file locator or digest")
        if (row["kind"], row["mime_type"]) != classify(path, file_id in indexed_ids):
            raise ValueError("original kind and MIME type differ from selection rules")
        byte_content(row)
        by_id[file_id] = row
    return by_id


def validate_model(model):
    if model is None:
        return
    if (not isinstance(model, dict) or set(model) != MODEL_FIELDS
            or type(model["dimension"]) is not int or not 1 <= model["dimension"] <= 2048
            or type(model["revision"]) is not int or not 0 <= model["revision"] < 2**32
            or any(not isinstance(model[k], str) or not 1 <= len(model[k].encode("utf-8")) <= 512
                   for k in MODEL_FIELDS - {"dimension", "revision"})):
        raise ValueError("invalid embedding model descriptor")
    if (model["dtype"], model["metric"], model["normalization"]) != ("float32-le", "cosine", "l2"):
        raise ValueError("unsupported embedding model encoding")


def context_rows(context):
    if type(context["schema_version"]) is not int or context["schema_version"] != VERSION:
        raise ValueError("unsupported context version")
    if len(context["segments"]) > MAX_SEGMENTS:
        raise ValueError("too many segments")
    return [
        dict(
            file_id=r["file_id"], segment_id=r["segment_id"],
            start=r["locator"]["start"], end=r["locator"]["end"],
            extractor_id=r["extractor"]["id"], extractor_version=r["extractor"]["version"], text=r["text"],
        )
        for r in context["segments"]
    ]


def restore_context(originals, rows, model, vectors):
    segments = {}
    for row in rows:
        file_id, segment_id, start, end = (row[k] for k in ("file_id", "segment_id", "start", "end"))
        original = originals.get(file_id)
        if (original is None or original["kind"] != "text" or segment_id in segments
                or segment_id != f"seg-{file_id}-{start}" or not 0 <= start <= end <= original["end"]
                or end - start > 2048 or original["payload"][start:end] != row["text"].encode("utf-8")):
            raise ValueError("segment locator or UTF-8 original bytes differ")
        segments[segment_id] = dict(
            file_id=file_id, path=original["path"], source_digest=original["source_digest"].hex(),
            segment_id=segment_id, locator={"type": "byte_range", "start": start, "end": end},
            extractor={"id": row["extractor_id"], "version": row["extractor_version"]}, text=row["text"],
        )
    if vectors and model is None:
        raise ValueError("vectors require a model")
    if model is not None and len(vectors) * (4 + 4 * model["dimension"]) > MAX_VECTOR_BYTES:
        raise ValueError("embedding byte limit exceeded")
    seen = set()
    for row in vectors:
        segment_id, values = row["segment_id"], row["values"]
        if (segment_id not in segments or segment_id in seen or len(values) != model["dimension"]
                or any(v is None or not math.isfinite(v) for v in values)):
            raise ValueError("embedding row does not match a segment or its model")
        seen.add(segment_id)
    return dict(schema_version=VERSION, segments=list(segments.values()), model=model, vectors=vectors)


def write_table(path, rows, expected_schema):
    table = pa.Table.from_pylist(rows, schema=expected_schema)
    lance.write_dataset(table, path, mode="create", data_storage_version="2.1")


def export_bundle(cli, helper, source, output):
    archive = local_path(source)
    target = new_output(output)
    stamp = source_stamp(archive)
    incoming = native(helper, "export", archive)
    if len(incoming) > MAX_CONTEXT_BYTES:
        raise ValueError("context size limit exceeded")
    context = json.loads(incoming)
    model, vectors = context["model"], context["vectors"]
    validate_model(model)
    segments = context_rows(context)
    indexed_ids = {row["file_id"] for row in segments}
    originals = []
    logical = omitted = 0
    for entry in list_archive(cli, archive):
        if entry["kind"] != "file":
            continue
        file_id, path, size = entry["id"], entry["path"], entry["size"]
        kind = classify(path, file_id in indexed_ids)
        if kind is None:
            omitted += 1
            continue
        logical += size
        if size > MAX_FILE_BYTES or logical > MAX_ORIGINAL_BYTES or len(originals) >= MAX_ORIGINALS:
            raise ValueError("original export budget exceeded")
        payload = native(cli, "read", archive, f"--path={path}")
        originals.append(dict(
            file_id=file_id, path=path, source_digest=bytes.fromhex(entry["content_digest"]),
            kind=kind[0], mime_type=kind[1], start=0, end=size, payload=payload,
        ))
    rows = original_map(originals, indexed_ids)
    reconstructed = restore_context(rows, segments, model, vectors)
    if reconstructed != context or source_stamp(archive) != stamp:
        raise ValueError("archive context or source changed during export")
    counts = {ORIGINALS: len(originals), SEGMENTS: len(segments)}
    with tempfile.TemporaryDirectory(prefix=".aiarc-lance-", dir=target.parent) as work:
        staging = Path(work) / "dataset"
        staging.mkdir()
        write_table(staging / ORIGINALS, originals, ORIGINAL_SCHEMA)
        write_table(staging / SEGMENTS, segments, SEGMENT_SCHEMA)
        if model is not None:
            write_table(staging / EMBEDDINGS, vectors, embedding_schema(model))
            counts[EMBEDDINGS] = len(vectors)
        (staging / MANIFEST).write_text(
            json.dumps(dict(schema_version=VERSION, model=model, counts=counts), indent=2) + "\n",
            encoding="utf-8",
        )
        inventory(staging)
        publish_directory(staging, target)
    return dict(originals=len(originals), segments=len(segments), embeddings=len(vectors),
                original_bytes=logical, omitted=omitted)


def inventory(root):
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("bundle must be a physical local directory")
    total = entries = 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(folder, name)
            parts = path.relative_to(root).parts
            attrs = path.lstat()
            entries += 1
            if len(parts) > 3 or entries > 128:
                raise ValueError("bundle layout or entry count outside limits")
            if stat.S_ISDIR(attrs.st_mode):
                if parts[0] not in {ORIGINALS, SEGMENTS, EMBEDDINGS} or (
                    len(parts) > 1 and (len(parts) != 2 or name not in {"data", "_versions", "_transactions"})
                ):
                    raise ValueError("unexpected bundle directory")
                continue
            if not stat.S_ISREG(attrs.st_mode) or attrs.st_nlink != 1:
                raise ValueError("bundle entries must be unlinked regular files")
            if len(parts) == 1 and name == MANIFEST and attrs.st_size <= 8192:
                continue
            if len(parts) != 3 or not (
                (parts[1] == "data" and name.endswith(".lance"))
                or (parts[1] == "_versions" and (name.endswith(".manifest") or name == "latest_version_hint.json"))
                or (parts[1] == "_transactions" and name.endswith(".txn"))
            ):
                raise ValueError("unexpected bundle file")
            total += attrs.st_size
            if total > MAX_BUNDLE_BYTES:
                raise ValueError("bundle size limit exceeded")


def read_table(path, expected_schema, count, limit, byte_limit):
    if type(count) is not int or not 0 <= count <= limit:
        raise ValueError(f"unexpected manifest row count for {path.name}")
    dataset = lance.dataset(path, version=1)
    if (dataset.latest_version != 1 or dataset.data_storage_version != "2.1"
            or dataset.base_paths() or dataset.list_indices()
            or not dataset.schema.equals(expected_schema, check_metadata=True)):
        raise ValueError(f"unexpected schema, version or base paths in {path.name}")
    locations = set()
    for fragment in dataset.get_fragments():
        if fragment.metadata.deletion_file is not None or fragment.metadata.overlays:
            raise ValueError("bundle fragments must be self-contained")
        for file in fragment.data_files():
            name = file.path()
            if file.base_id is not None or not re.fullmatch(r"[a-f0-9]+\.lance", name):
                raise ValueError("bundle references a nonlocal data file")
            locations.add(name)
    data_dir = path / "data"
    local_files = {file.name for file in data_dir.iterdir()} if data_dir.exists() else set()
    if locations != local_files:
        raise ValueError("bundle data directory differs from the manifest")
    if dataset.count_rows() != count:
        raise ValueError("Lance row count differs from the bundle manifest")
    scanner = dataset.scanner(limit=count + 1, batch_size=32, batch_readahead=1, fragment_readahead=1)
    rows = []
    observed_bytes = 0
    for batch in scanner.to_batches():
        observed_bytes += batch.nbytes
        if observed_bytes > byte_limit or len(rows) + batch.num_rows > count:
            raise ValueError(f"decoded row or byte limit exceeded in {path.name}")
        if any(column.null_count for column in batch.columns):
            raise ValueError(f"unexpected null field in {path.name}")
        rows.extend(batch.to_pylist())
    if len(rows) != count:
        raise ValueError(f"unexpected row count in {path.name}")
    return rows


def import_bundle(cli, helper, source, output):
    root = local_path(source)
    target = new_output(output)
    inventory(root)
    manifest = json.loads((root / MANIFEST).read_bytes())
    if (set(manifest) != {"schema_version", "model", "counts"} or type(manifest["schema_version"]) is not int
            or manifest["schema_version"] != VERSION):
        raise ValueError("unsupported bundle manifest")
    model, counts = manifest["model"], manifest["counts"]
    validate_model(model)
    names = {ORIGINALS, SEGMENTS} | ({EMBEDDINGS} if model is not None else set())
    if set(counts) != names or {entry.name for entry in root.iterdir()} != names | {MANIFEST}:
        raise ValueError("bundle table inventory differs from the manifest")
    segments = read_table(root / SEGMENTS, SEGMENT_SCHEMA, counts[SEGMENTS], MAX_SEGMENTS, 32 << 20)
    rows = read_table(root / ORIGINALS, ORIGINAL_SCHEMA, counts[ORIGINALS], MAX_ORIGINALS,
                      MAX_ORIGINAL_BYTES + (8 << 20))
    vectors = [] if model is None else read_table(
        root / EMBEDDINGS, embedding_schema(model), counts[EMBEDDINGS], MAX_SEGMENTS,
        MAX_VECTOR_BYTES + (1 << 20),
    )
    originals = original_map(rows, {r["file_id"] for r in segments})
    context = json.dumps(restore_context(originals, segments, model, vectors), allow_nan=False).encode()
    if len(context) > MAX_CONTEXT_BYTES:
        raise ValueError("context size limit exceeded")
    with tempfile.TemporaryDirectory(prefix=".aiarc-lance-", dir=target.parent) as work:
        scratch = Path(work)
        files = scratch / "originals"
        files.mkdir()
        for row in originals.values():
            path = files.joinpath(*path_parts(row["path"]))
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(row["payload"])
        basic = scratch / "originals.aiarc"
        native(cli, "pack", files, "--output", basic)
        packed = {r["path"]: (r["size"], r["content_digest"]) for r in list_archive(cli, basic) if r["kind"] == "file"}
        expected = {r["path"]: (r["end"], r["source_digest"].hex()) for r in originals.values()}
        if packed != expected:
            raise ValueError("restored length or original BLAKE3 digest differs from the Lance locator")
        native(cli, "verify", basic, "--full")
        native(helper, "import", basic, target, input_bytes=context)
    return dict(originals=len(originals), segments=len(segments), embeddings=len(vectors),
                original_bytes=sum(r["end"] for r in originals.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aiarc", required=True, help="path to the existing AIARC CLI")
    parser.add_argument("--context", required=True, help="path to the aiarc_lance_context example")
    parser.add_argument("operation", choices=["export", "import"])
    parser.add_argument("source")
    parser.add_argument("output")
    args = parser.parse_args()
    try:
        operation = export_bundle if args.operation == "export" else import_bundle
        result = operation(local_path(args.aiarc), local_path(args.context), args.source, args.output)
    except subprocess.CalledProcessError as error:
        print(error.stderr.decode("utf-8", "replace").strip() or str(error), file=sys.stderr)
        return 1
    except (ValueError, OSError, TypeError, KeyError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
