"""Exercise Intelligent Archive differential sync over a loopback S3 endpoint."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

from blake3 import blake3

from .s3_sync_backend import CommitUncertain, Conflict, S3Store, StoreError, local_client


TOKEN = re.compile(r"[0-9a-f]{64}\Z")
ZERO = "0" * 64
HEADER = struct.Struct("<8sQ32sQ32sI")
PIECE = struct.Struct("<32sI")
MAX_PIECES = 16_384
MAX_BLOB = 1 << 20
MAX_ARCHIVE = 256 << 20
MAX_REVISIONS = 256
MAX_MANIFEST = HEADER.size + PIECE.size * MAX_PIECES
MAX_HISTORY_BYTES = 16 << 20


@dataclass(frozen=True)
class Manifest:
    revision: int
    parent: str | None
    archive_bytes: int
    pieces: dict[str, int]


def checked_token(value):
    if not isinstance(value, str) or not TOKEN.fullmatch(value) or value == ZERO:
        raise StoreError("expected a canonical manifest or object digest")
    return value


def parse_manifest(data):
    if not HEADER.size <= len(data) <= MAX_MANIFEST:
        raise StoreError("invalid sync manifest length")
    magic, revision, parent, archive_bytes, _, count = HEADER.unpack_from(data)
    if magic != b"AIARCS01" or not 1 <= revision <= MAX_REVISIONS:
        raise StoreError("invalid sync manifest version or revision")
    parent = parent.hex()
    if (parent == ZERO) != (revision == 1) or not 160 <= archive_bytes <= MAX_ARCHIVE:
        raise StoreError("invalid sync manifest parent or archive length")
    if not 1 <= count <= MAX_PIECES or len(data) != HEADER.size + count * PIECE.size:
        raise StoreError("invalid sync manifest piece count")
    total = 0
    pieces = {}
    for raw_digest, length in PIECE.iter_unpack(memoryview(data)[HEADER.size:]):
        digest = checked_token(raw_digest.hex())
        if not 1 <= length <= MAX_BLOB or pieces.setdefault(digest, length) != length:
            raise StoreError("invalid sync manifest piece length")
        total += length
    if total != archive_bytes:
        raise StoreError("sync manifest archive length mismatch")
    return Manifest(revision, None if parent == ZERO else parent, archive_bytes, pieces)


def checked_content(data, digest, size=None):
    if size is not None and len(data) != size:
        raise StoreError("sync object length mismatch")
    if blake3(data).hexdigest() != digest:
        raise StoreError("sync object BLAKE3 mismatch")
    return data


def get_manifest(store, digest, maximum=MAX_MANIFEST):
    data = checked_content(store.get_object(checked_token(digest), maximum), digest)
    return data, parse_manifest(data)


def native(cli, *arguments):
    process = subprocess.run([cli, "sync", *arguments, "--json"], capture_output=True, timeout=120)
    if process.returncode != 0:
        message = process.stderr.decode("utf-8", errors="replace").strip()
        raise StoreError(f"local aiarc sync {arguments[0]} failed ({process.returncode}): {message}")
    value = json.loads(process.stdout)
    if value.get("schema_version") != 1:
        raise StoreError("unexpected local aiarc receipt")
    return value


def scratch_store(cli, directory, head):
    path = Path(directory).resolve() / "store"
    native(cli, "init", path)
    if head is not None:
        (path / "HEAD").write_bytes((head + "\n").encode("ascii"))
    return path


def local_object(path, digest, maximum):
    with (path / "objects" / digest).open("rb") as file:
        data = file.read(maximum + 1)
    if len(data) > maximum:
        raise StoreError("local sync object exceeds budget")
    return checked_content(data, digest)


def finish_commit(store, etag, digest):
    try:
        store.commit_head(etag, digest)
        return False
    except CommitUncertain as uncertain:
        try:
            observed = store.read_head()
        except StoreError as read_error:
            raise uncertain from read_error
        if observed is not None and observed[0] == digest:
            return True
        # Reading the old or a different HEAD does not justify retrying a PUT.
        raise


def push(cli, store: S3Store, source: Path, expected: str | None, generation: int | None = None):
    if expected is not None:
        checked_token(expected)
    observed = store.read_head()
    token, etag = observed if observed is not None else (None, None)
    if expected != token:
        raise Conflict("sync HEAD differs from the expected manifest")

    parent_bytes = 0
    with tempfile.TemporaryDirectory(prefix="aiarc-s3-push-") as temporary:
        path = scratch_store(cli, temporary, token)
        if token is not None:
            record, _ = get_manifest(store, token)
            parent_bytes = len(record)
            (path / "objects" / token).write_bytes(record)
        flags = ["--generation", str(generation)] if generation is not None else []
        local = native(cli, "push", path, source, "--expect", token or "none", *flags)
        digest = checked_token(local["manifest"])
        record = local_object(path, digest, MAX_MANIFEST)
        manifest = parse_manifest(record)
        if (manifest.parent != expected or manifest.revision != local["revision"]
                or manifest.archive_bytes != local["archive_bytes"]):
            raise StoreError("local sync manifest lineage mismatch")

        if digest in manifest.pieces:
            raise StoreError("sync manifest cannot reference itself")
        written = reused = bytes_written = reuse_downloads = 0
        for key, length in {**manifest.pieces, digest: len(record)}.items():
            data = record if key == digest else local_object(path, key, length)
            if len(data) != length:
                raise StoreError("local sync object length mismatch")
            created, read_bytes = store.write_object(key, data)
            reuse_downloads += read_bytes
            if created:
                written += 1
                bytes_written += length
            else:
                reused += 1
        reconciled = finish_commit(store, etag, digest)

    return {**local, "objects_written": written, "objects_reused": reused,
            "bytes_written": bytes_written, "reuse_validation_bytes": reuse_downloads,
            "parent_manifest_bytes": parent_bytes, "commit_reconciled": reconciled}


def pull(cli, store: S3Store, output: Path, requested: str | None = None):
    if requested is not None:
        checked_token(requested)
    observed = store.read_head()
    if observed is None:
        raise StoreError("sync store has no committed revisions")
    head = checked_token(observed[0])
    token = head
    history_bytes = 0
    manifests = {}
    child = None
    while True:
        maximum = min(MAX_MANIFEST, MAX_HISTORY_BYTES - history_bytes)
        if maximum < HEADER.size:
            raise StoreError("sync manifest history exceeds the download budget")
        record, manifest = get_manifest(store, token, maximum)
        if child is not None and manifest.revision + 1 != child:
            raise StoreError("invalid sync manifest ancestry")
        history_bytes += len(record)
        manifests[token] = record
        if requested is None or requested == token:
            break
        if manifest.parent is None:
            raise StoreError("manifest is absent from the committed history")
        child, token = manifest.revision, manifest.parent

    with tempfile.TemporaryDirectory(prefix="aiarc-s3-pull-") as temporary:
        path = scratch_store(cli, temporary, head)
        for key, record in manifests.items():
            (path / "objects" / key).write_bytes(record)
        for key, size in manifest.pieces.items():
            if key in manifests:
                checked_content(manifests[key], key, size)
                continue
            data = checked_content(store.get_object(key, size), key, size)
            (path / "objects" / key).write_bytes(data)
        return native(cli, "pull", path, "--output", output, "--manifest", token)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--prefix", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("head")
    upload = commands.add_parser("push")
    upload.add_argument("source", type=Path)
    upload.add_argument("--expect", required=True)
    upload.add_argument("--generation", type=int)
    restore = commands.add_parser("pull")
    restore.add_argument("--output", type=Path, required=True)
    restore.add_argument("--manifest")
    args = parser.parse_args()
    try:
        cli = args.cli.resolve(strict=True)
        store = S3Store(local_client(args.endpoint), args.bucket, args.prefix)
        if args.command == "head":
            observed = store.read_head()
            receipt = {"schema_version": 1, "manifest": None if observed is None else observed[0]}
        elif args.command == "push":
            expected = None if args.expect == "none" else args.expect
            receipt = push(cli, store, args.source, expected, args.generation)
        else:
            receipt = pull(cli, store, args.output, args.manifest)
    except (OSError, subprocess.TimeoutExpired, StoreError) as error:
        outcome = "conflict" if isinstance(error, Conflict) else (
            "commit-uncertain" if isinstance(error, CommitUncertain) else "failed")
        print(json.dumps({"schema_version": 1, "status": outcome, "message": str(error)}), file=sys.stderr)
        return {"conflict": 7, "commit-uncertain": 8}.get(outcome, 1)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
