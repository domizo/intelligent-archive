"""Internal format experiment. Script callers use only freshly generated fixtures."""

import os
import tempfile
from pathlib import Path

import apsw
import zstandard as zstd
from blake3 import blake3
from fastcdc import fastcdc

SCHEMA = """
CREATE TABLE files(path TEXT PRIMARY KEY, size INTEGER, digest BLOB) WITHOUT ROWID;
CREATE TABLE chunks(id INTEGER PRIMARY KEY, digest BLOB, raw_len INTEGER, codec INTEGER,
                    UNIQUE(digest, raw_len));
CREATE TABLE payloads(id INTEGER PRIMARY KEY, data BLOB);
CREATE TABLE refs(path TEXT, start INTEGER, chunk INTEGER, PRIMARY KEY(path, start)) WITHOUT ROWID;
"""


def chunks(path, avg, split):
    if not path.stat().st_size:
        return
    if split == "cdc":
        for cut in fastcdc(
            path, min_size=avg // 4, avg_size=avg, max_size=avg * 4, fat=True
        ):
            yield cut.data
    else:
        with path.open("rb") as source:
            if split == "file":  # Deliberately limited to the small synthetic suite.
                if path.stat().st_size > 8 << 20:
                    raise ValueError("whole-file PoC sample exceeds 8 MiB")
                yield source.read(8 << 20)
            else:
                yield from iter(lambda: source.read(avg), b"")


def decode(stored, codec, size, digest):
    if (
        not 0 < size <= 8 * 1024 * 1024
        or not 0 < len(stored) <= size
        or codec not in (0, 1)
    ):
        raise ValueError("invalid chunk")
    raw = stored
    if codec:
        if zstd.frame_content_size(stored) != size:
            raise ValueError("frame size mismatch")
        raw = zstd.ZstdDecompressor(max_window_size=8192).decompress(
            stored, max_output_size=size, allow_extra_data=False
        )
    if len(raw) != size or blake3(raw).digest() != digest:
        raise ValueError("chunk integrity failure")
    return raw


def pack(root, output, avg=64 << 10, level=3, split="cdc"):
    if (
        root.is_symlink()
        or not root.is_dir()
        or output.parent.resolve().is_relative_to(root.resolve())
    ):
        raise ValueError("input directory or output location is unsafe")
    if output.is_symlink() or output.exists():
        raise FileExistsError("experiment output already exists")
    with tempfile.TemporaryDirectory(dir=output.parent) as stage:
        staged = Path(stage) / "internal.sqlite"
        stats = write_database(root, staged, avg, level, split)
        os.link(staged, output)
    return stats


def write_database(root, output, avg, level, split):
    stats = dict(logical=0, unique_raw=0, stored=0, chunks=0, raw_chunks=0, refs=0)
    compressor = zstd.ZstdCompressor(level=level)
    with apsw.Connection(str(output)) as db:
        db.execute(SCHEMA)
        for path in sorted(root.rglob("*")):
            name = path.relative_to(root).as_posix()
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ValueError("special input")
            if path.is_dir():
                db.execute("INSERT INTO files VALUES(?,0,NULL)", (name,))
                continue
            hasher, pos = blake3(), 0
            for raw in chunks(path, avg, split):
                digest = blake3(raw).digest()
                hit = db.execute(
                    "SELECT id,codec FROM chunks WHERE digest=? AND raw_len=?",
                    (digest, len(raw)),
                ).fetchone()
                if hit:
                    cid, codec = hit
                    data = db.execute(
                        "SELECT data FROM payloads WHERE id=?", (cid,)
                    ).get
                    if decode(data, codec, len(raw), digest) != raw:
                        raise ValueError("dedup byte mismatch")
                else:
                    encoded = compressor.compress(raw)
                    codec = int(len(encoded) < len(raw))
                    data = encoded if codec else raw
                    db.execute(
                        "INSERT INTO chunks(digest,raw_len,codec) VALUES(?,?,?)",
                        (digest, len(raw), codec),
                    )
                    cid = db.last_insert_rowid()
                    db.execute("INSERT INTO payloads VALUES(?,?)", (cid, data))
                    stats["chunks"] += 1
                    stats["raw_chunks"] += int(not codec)
                    stats["unique_raw"] += len(raw)
                    stats["stored"] += len(data)
                db.execute("INSERT INTO refs VALUES(?,?,?)", (name, pos, cid))
                stats["refs"] += 1
                hasher.update(raw)
                pos += len(raw)
            db.execute("INSERT INTO files VALUES(?,?,?)", (name, pos, hasher.digest()))
            stats["logical"] += pos
    return stats


class MeterFile(apsw.VFSFile):
    def __init__(self, base, name, flags, meter):
        self.meter = meter
        super().__init__(base, name, flags)

    def xRead(self, amount, offset):
        self.meter.append((offset, amount))
        return super().xRead(amount, offset)


class Meter(apsw.VFS):
    def __init__(self):
        self.reads = []
        self.base = apsw.vfs_names()[0]
        self.name = "aiarc-poc-meter"
        super().__init__(self.name, self.base)

    def xOpen(self, name, flags):
        return MeterFile(self.base, name, flags, self.reads)


def read_range(db, path, start, length):
    file = db.execute("SELECT size,digest FROM files WHERE path=?", (path,)).fetchone()
    if (
        not file
        or file[1] is None
        or min(start, length) < 0
        or start + length > file[0]
    ):
        raise ValueError("invalid range")
    result = bytearray()
    raw_bytes = stored_bytes = 0
    if length:
        first = db.execute(
            "SELECT max(start) FROM refs WHERE path=? AND start<=?", (path, start)
        ).get
        rows = db.execute(
            """SELECT r.start,p.data,c.codec,c.raw_len,c.digest FROM refs r
            JOIN chunks c ON c.id=r.chunk JOIN payloads p ON p.id=c.id
            WHERE r.path=? AND r.start>=? AND r.start<? ORDER BY r.start""",
            (path, first, start + length),
        )
        for pos, stored, codec, size, digest in rows:
            raw = decode(stored, codec, size, digest)
            result.extend(raw[max(0, start - pos) : min(size, start + length - pos)])
            raw_bytes += size
            stored_bytes += len(stored)
    if len(result) != length:
        raise ValueError("invalid references")
    return bytes(result), raw_bytes, stored_bytes


def verify(root, output, destination, expected, allow_whole_file=False):
    from experiments.corpus import manifest

    destination.mkdir(mode=0o700)
    # dbstat supplies physical payload-page ownership independently of measured queries.
    with apsw.Connection(str(output), flags=apsw.SQLITE_OPEN_READONLY) as meta:
        page_size = meta.pragma("page_size")
        payload_pages = {
            p
            for (p,) in meta.execute("SELECT pageno FROM dbstat WHERE name='payloads'")
        }
    if not payload_pages:
        raise ValueError("payload-page inventory missing")
    meter = Meter()
    try:
        with apsw.Connection(
            str(output), flags=apsw.SQLITE_OPEN_READONLY, vfs=meter.name
        ) as db:
            db.pragma("mmap_size", 0)
            entries = list(
                db.execute("SELECT path,size,digest FROM files ORDER BY path")
            )
            list_reads = list(meter.reads)
            list_pages = {
                p
                for pos, n in list_reads
                for p in range(pos // page_size + 1, (pos + n - 1) // page_size + 2)
            }
            if payload_pages & list_pages:
                raise ValueError("listing read payload pages")
            meter.reads.clear()
            target = "B06/random.bin"
            start, length = 707301, 4096
            sample, raw, stored = read_range(db, target, start, length)
            with (root / target).open("rb") as source:
                source.seek(start)
                if sample != source.read(length):
                    raise ValueError("partial read mismatch")
            io = sum(n for _, n in meter.reads)
            if io >= output.stat().st_size or (
                not allow_whole_file and raw >= (root / target).stat().st_size
            ):
                raise ValueError("partial read consumed the entire archive or source")
            if {n for n, _, _ in entries} != set(expected):
                raise ValueError("entry set mismatch")
            for name, size, digest in entries:
                # The independent, local input manifest bounds each output before writing.
                dest = destination / name
                if digest is None:
                    if size != 0 or expected[name] is not None:
                        raise ValueError("directory record mismatch")
                    dest.mkdir()
                    continue
                if not isinstance(digest, bytes) or expected[name] != [
                    size,
                    digest.hex(),
                ]:
                    raise ValueError("file size or digest mismatch")
                with dest.open("xb") as sink:
                    for pos in range(0, size, 1 << 20):
                        sink.write(
                            read_range(db, name, pos, min(1 << 20, size - pos))[0]
                        )
            try:
                read_range(db, target, -1, 1)
            except ValueError:
                pass
            else:
                raise ValueError("invalid range accepted")
        if manifest(destination) != expected:
            raise ValueError("restored paths, sizes or digests differ")
        return dict(
            range_requested=length,
            range_stored=stored,
            range_decoded=raw,
            range_vfs=io,
            list_payload_pages=0,
            list_vfs=sum(n for _, n in list_reads),
            files=sum(v is not None for v in expected.values()),
            dirs=sum(v is None for v in expected.values()),
            full_blake3_match=True,
        )
    finally:
        meter.unregister()
