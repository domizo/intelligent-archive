"""Rank bounded, geometry-only OBJ meshes from an archive or a local query."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time


WORKER = Path(__file__).with_name("mesh_blender_worker.py").resolve()
MAX_OBJ_BYTES = 4 << 20
MAX_INDEX_BYTES = 64 << 20
MAX_ARCHIVE_BYTES = 256 << 20
MAX_ENTRIES = 8192
PAGE_SIZE = 256
MAX_CANDIDATES = 32
MAX_QUERIES = 32
MAX_VERTICES = 50_000
MAX_TRIANGLES = 50_000
MAX_DESCRIPTOR_BYTES = 1 << 20
DESCRIPTOR_DIMENSION = 41
TOP_K = 5
COORDINATE = re.compile(rb"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
INDEX = re.compile(rb"[1-9][0-9]{0,4}")


class InvalidMesh(ValueError):
    """The input does not match the geometry-only OBJ profile."""


class MeshLimit(ValueError):
    """The mesh exceeds the resource budget of the trial."""


def check_time(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise MeshLimit("mesh-search processing deadline")
    return remaining


def geometry_only(data):
    """Admit only finite vertices and already-defined, triangular face references."""
    if len(data) > MAX_OBJ_BYTES:
        raise MeshLimit("OBJ byte limit")
    vertices = triangles = 0
    geometry = bytearray()
    for line in data.splitlines():
        line = line.strip()
        if not line or line.startswith(b"#"):
            continue
        if len(line) > 256:
            raise MeshLimit("OBJ record length")
        chunks = line.split()
        if len(chunks) != 4:
            raise InvalidMesh("expected a vertex or triangular face")
        tag, *values = chunks
        if tag == b"v":
            if not all(COORDINATE.fullmatch(value) and abs(float(value)) <= 1e9
                       for value in values):
                raise InvalidMesh("invalid or unbounded OBJ vertex")
            vertices += 1
        elif tag == b"f":
            if not all(INDEX.fullmatch(value) and int(value) <= vertices for value in values):
                raise InvalidMesh("expected positive OBJ face indices referring to earlier vertices")
            if len({int(value) for value in values}) != 3:
                raise InvalidMesh("repeated OBJ vertex in triangle")
            triangles += 1
        else:
            raise InvalidMesh("only geometry-only OBJ vertex and face directives are supported")
        if vertices > MAX_VERTICES or triangles > MAX_TRIANGLES:
            raise MeshLimit("OBJ vertex or triangle count")
        geometry.extend(b" ".join(chunks) + b"\n")
    if vertices < 3 or not triangles:
        raise InvalidMesh("expected a triangle mesh")
    return geometry


def read_query(path):
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise InvalidMesh("OBJ query must be a regular file")
        if before.st_size > MAX_OBJ_BYTES:
            raise MeshLimit("OBJ query byte limit")
        data = source.read(MAX_OBJ_BYTES + 1)
        after = os.fstat(source.fileno())
    if (len(data) != before.st_size or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns):
        raise InvalidMesh("OBJ query changed during reading")
    return geometry_only(data)


def archive_entries(archive, deadline):
    after = None
    count = 0
    while True:
        check_time(deadline)
        page = archive.list(after=after, limit=PAGE_SIZE)
        count += len(page["entries"])
        if count > MAX_ENTRIES:
            raise MeshLimit("archive entry limit")
        yield from page["entries"]
        after = page["next_cursor"]
        if after is None:
            return


def write_geometry(directory, name, data):
    with (directory / name).open("xb") as output:
        output.write(data)


def archive_meshes(archive, directory, deadline, coverage):
    staged = {}
    for entry in archive_entries(archive, deadline):
        if entry["kind"] != "file" or not entry["path"].lower().endswith(".obj"):
            continue
        coverage["candidates"] += 1
        if (coverage["candidates"] > MAX_CANDIDATES or entry["size"] > MAX_OBJ_BYTES
                or entry["size"] > MAX_INDEX_BYTES - coverage["original_bytes_read"]):
            coverage["limited"] += 1
            continue
        check_time(deadline)
        original = archive.read(entry["path"])
        coverage["original_bytes_read"] += len(original)
        try:
            geometry = geometry_only(original)
        except MeshLimit:
            coverage["limited"] += 1
            continue
        except InvalidMesh:
            coverage["invalid"] += 1
            continue
        name = f'archive-{entry["id"]:07d}.obj'
        write_geometry(directory, name, geometry)
        staged[name] = entry
    return staged


def blender_executable(candidate):
    executable = Path(candidate) if candidate else Path(
        shutil.which("blender") or "/Applications/Blender.app/Contents/MacOS/Blender"
    )
    executable = executable.resolve(strict=True)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("provide the path to an installed Blender executable")
    return executable


def compute_descriptors(blender, directory, temporary, names, deadline):
    result = temporary / "descriptors.json"
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("BLENDER_USER_", "BLENDER_SYSTEM_"))
    }
    env["BLENDER_USER_RESOURCES"] = str(temporary / "blender-profile")
    start = time.monotonic()
    subprocess.run(
        [blender, "--background", "--factory-startup", "--disable-autoexec", "--threads", "2",
         "--python-exit-code", "1", "--python", WORKER, "--", directory, result],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=temporary, env=env, check=True, timeout=check_time(deadline),
    )
    worker_ms = (time.monotonic() - start) * 1000
    with result.open("rb") as stream:
        data = stream.read(MAX_DESCRIPTOR_BYTES + 1)
    if len(data) > MAX_DESCRIPTOR_BYTES:
        raise MeshLimit("mesh descriptor response limit")
    response = json.loads(data)
    if (not isinstance(response, dict) or response.get("schema_version") != 1
            or response.get("backend") != "blender"
            or not isinstance(response.get("backend_version"), str)
            or not isinstance(response.get("models"), dict) or set(response["models"]) != names):
        raise ValueError("unexpected mesh descriptor response")
    for model in response["models"].values():
        if model is None:
            continue
        values = model.get("descriptor") if isinstance(model, dict) else None
        if (not isinstance(values, list) or len(values) != DESCRIPTOR_DIMENSION
                or not all(type(value) in (int, float) and 0 <= value <= 1000 for value in values)):
            raise ValueError("invalid mesh descriptor values")
    return response, worker_ms


def search(descriptor, indexed, query):
    start = time.monotonic()
    ranked = sorted(
        (math.dist(descriptor, vector), identity, record)
        for identity, record, vector in indexed
    )
    hits = []
    for distance, identity, record in ranked[:TOP_K]:
        hits.append({
            "file_id": identity, "path": record["path"], "source_digest": record["content_digest"],
            "locator": {"type": "byte_range", "start": 0, "end": record["size"]},
            "distance": distance,
        })
    return {"query": query.name, "query_ms": (time.monotonic() - start) * 1000, "results": hits}


def run(archive_path, query_paths, blender):
    import intelligent_archive as ia

    info = archive_path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("expected a regular archive of at most 256 MiB")
    start = time.monotonic()
    deadline = start + 90
    coverage = dict(candidates=0, indexed=0, invalid=0, limited=0, original_bytes_read=0)
    with (ia.open(archive_path) as archive,
          tempfile.TemporaryDirectory(prefix="aiarc-mesh-") as temporary_name):
        temporary = Path(temporary_name).resolve()
        directory = temporary / "geometry"
        directory.mkdir()
        query_names = []
        for ordinal, query in enumerate(query_paths):
            check_time(deadline)
            name = f"query-{ordinal:02d}.obj"
            write_geometry(directory, name, read_query(query))
            query_names.append(name)
        entries = archive_meshes(archive, directory, deadline, coverage)
        response, worker_ms = compute_descriptors(
            blender, directory, temporary, set(query_names).union(entries), deadline,
        )
        models = response["models"]
        indexed = []
        for name, record in entries.items():
            model = models[name]
            if model is None:
                coverage["invalid"] += 1
            else:
                indexed.append((record["id"], record, model["descriptor"]))
        coverage["indexed"] = len(indexed)
        index_ms = (time.monotonic() - start) * 1000
        results = []
        for name, path in zip(query_names, query_paths, strict=True):
            check_time(deadline)
            model = models[name]
            if model is None:
                raise InvalidMesh("query has no usable triangle surface")
            results.append(search(model["descriptor"], indexed, path))
        archive.verify()
        check_time(deadline)
    return {
        "schema_version": 1,
        "backend": {"id": "blender", "version": response["backend_version"]},
        "descriptor": {"id": "surface-distance-distribution", "dimension": DESCRIPTOR_DIMENSION,
                       "samples": 4096, "metric": "l2"},
        "coverage": coverage,
        "index_ms": index_ms,
        "worker_ms": worker_ms,
        "index_scope": "archive and query geometry preparation and sampling in one Blender process",
        "queries": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--blender", help="installed Blender executable")
    parser.add_argument("queries", nargs="+", type=Path)
    args = parser.parse_intermixed_args()
    if len(args.queries) > MAX_QUERIES:
        parser.error("provide no more than 32 query meshes")
    try:
        response = run(args.archive, args.queries, blender_executable(args.blender))
        print(json.dumps(response, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError, ImportError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"mesh-search: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
