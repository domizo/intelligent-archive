"""Convert supported ZIP archives and Basic 0.1 archives using the local Core CLI."""

import argparse
import calendar
from contextlib import contextmanager
from datetime import datetime
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
import zlib


MAX_IMAGE = 256 << 20
MAX_ORIGINALS = 128 << 20
MAX_CENTRAL = 4 << 20
MAX_ENTRIES = 8192
BUFFER = 64 << 10
EOCD = struct.Struct("<4s4H2IH")
LOCAL = struct.Struct("<4s5H3I2H")
DESCRIPTOR = struct.Struct("<3I")
ENDS = b"PK\x05\x06"
LOCAL_SIGNATURE = b"PK\x03\x04"
DESCRIPTOR_SIGNATURE = b"PK\x07\x08"
STREAMING = 1 << 3
UTF8 = 1 << 11
ALLOWED_FLAGS = UTF8 | STREAMING | 0b110
ZIP_EPOCH = calendar.timegm((1980, 1, 1, 0, 0, 0))
ZIP_LAST = calendar.timegm((2107, 12, 31, 23, 59, 58))
CODECS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}


def absolute(path):
    return path if path.is_absolute() else Path.cwd() / path


def trusted_directory(info):
    return (stat.S_ISDIR(info.st_mode) and info.st_uid in (0, os.geteuid())
            and (not info.st_mode & 0o022 or bool(info.st_mode & stat.S_ISVTX)))


def open_output_parent(path):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    handle = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            if component == "..":
                raise ValueError("output directory contains a parent traversal")
            child = os.open(component, flags, dir_fd=handle)
            os.close(handle)
            handle = child
            if not trusted_directory(os.fstat(handle)):
                raise ValueError("output directory has an untrusted ancestor")
        return handle
    except BaseException:
        os.close(handle)
        raise


@contextmanager
def new_output(path):
    parent = open_output_parent(path.parent)
    stage = f".aiarc-zip-{secrets.token_hex(12)}"
    try:
        try:
            os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(f"output already exists: {path}")
        os.mkdir(stage, 0o700, dir_fd=parent)
        try:
            staging = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            try:
                flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                with os.fdopen(os.open("payload", flags, 0o600, dir_fd=staging), "w+b") as output:
                    try:
                        yield output
                        output.flush()
                        os.fsync(output.fileno())
                        current = open_output_parent(path.parent)
                        try:
                            if not os.path.samestat(os.fstat(current), os.fstat(parent)):
                                raise ValueError("output parent changed during conversion")
                        finally:
                            os.close(current)
                        os.link("payload", path.name, src_dir_fd=staging, dst_dir_fd=parent,
                                follow_symlinks=False)
                        try:
                            os.fsync(parent)
                        except OSError as error:
                            raise OSError(f"output published but parent directory sync failed: {path}") from error
                    finally:
                        os.unlink("payload", dir_fd=staging)
            finally:
                os.close(staging)
        finally:
            os.rmdir(stage, dir_fd=parent)
    finally:
        os.close(parent)


def identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def image_input(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_IMAGE:
            raise ValueError("expected a regular archive of at most 256 MiB")
        yield stream, before.st_size
        if identity(before) != identity(os.fstat(stream.fileno())):
            raise ValueError("opened input archive changed during conversion")


def read_exact(stream, count):
    value = stream.read(count)
    if len(value) != count:
        raise ValueError("truncated ZIP data")
    return value


def zip_envelope(stream, size):
    if size < EOCD.size:
        raise ValueError("truncated ZIP footer")
    base = max(0, size - EOCD.size - 65535)
    stream.seek(base)
    tail = read_exact(stream, size - base)
    position = tail.rfind(ENDS)
    if position < 0 or len(tail) - position < EOCD.size:
        raise ValueError("missing ZIP footer")
    _, disk, central_disk, disk_entries, entries, length, central, comment = EOCD.unpack_from(tail, position)
    footer = base + position
    if (disk or central_disk or disk_entries != entries or entries > MAX_ENTRIES
            or length > MAX_CENTRAL or len(tail) - position != EOCD.size + comment
            or central + length != footer):
        raise ValueError("unsupported split, ZIP64, or out-of-bounds ZIP directory")
    # zipfile can take 64-bit offsets from the locator even if the classic
    # footer has ordinary values. Reject that override before parsing metadata.
    if footer >= 20:
        stream.seek(footer - 20)
        if read_exact(stream, 4) == b"PK\x06\x07":
            raise ValueError("unsupported ZIP64 locator")
    return central, entries


def checked_name(info):
    directory = info.orig_filename.endswith("/")
    name = info.orig_filename.removesuffix("/")
    parts = name.split("/")
    if (info.orig_filename != info.filename or len(name.encode()) > 4096 or len(parts) > 128
            or any(not part or part in {".", ".."} or part.endswith((".", " "))
                   or len(part.encode()) > 255 for part in parts)
            or any(character in '\\:<>"|?*' or unicodedata.category(character) == "Cc"
                   for character in name)):
        raise ValueError("unsafe ZIP entry path")
    mode = stat.S_IFMT(info.external_attr >> 16)
    expected = stat.S_IFDIR if directory else stat.S_IFREG
    if (mode not in (0, expected) or (not directory and info.external_attr & 0x10)
            or info.external_attr & 0x08 or (directory and (info.file_size or info.CRC))):
        raise ValueError("unsupported ZIP entry type")
    return name, parts, directory


def checked_extra(data, name):
    offset = 0
    while offset < len(data):
        start = offset + 4
        if start > len(data):
            raise ValueError("invalid ZIP extra field")
        field, size = struct.unpack_from("<HH", data, offset)
        offset = start + size
        if offset > len(data):
            raise ValueError("invalid ZIP extra field length")
        if field == 0x7075:
            value = data[start:offset]
            if len(value) < 5 or value[0] != 1 or value[5:].decode("utf-8") != name:
                raise ValueError("conflicting ZIP Unicode path")


def member_offset(stream, info, limit, encoding):
    if info.flag_bits & ~ALLOWED_FLAGS or info.compress_type not in CODECS:
        raise ValueError("unsupported ZIP compression or encryption")
    if info.compress_type == zipfile.ZIP_STORED and info.compress_size != info.file_size:
        raise ValueError("stored ZIP size mismatch")
    if info.header_offset < 0 or info.header_offset + LOCAL.size > limit:
        raise ValueError("out-of-bounds ZIP local header")
    stream.seek(info.header_offset)
    magic, _, flags, method, _, _, crc, stored, length, name_length, extra_length = LOCAL.unpack(
        read_exact(stream, LOCAL.size))
    body = stream.tell() + name_length + extra_length
    end = body + info.compress_size
    if (magic != LOCAL_SIGNATURE or flags != info.flag_bits or method != info.compress_type
            or end > limit):
        raise ValueError("inconsistent ZIP local header")
    name = read_exact(stream, name_length).decode("utf-8" if flags & UTF8 else encoding)
    if name != info.orig_filename:
        raise ValueError("inconsistent ZIP local path")
    checked_extra(read_exact(stream, extra_length), name)
    expected = info.CRC, info.compress_size, info.file_size
    values = crc, stored, length
    if flags & STREAMING:
        stream.seek(end)
        descriptor_length = limit - end
        if descriptor_length not in (DESCRIPTOR.size, DESCRIPTOR.size + 4):
            raise ValueError("invalid ZIP data descriptor length")
        if descriptor_length != DESCRIPTOR.size and read_exact(stream, 4) != DESCRIPTOR_SIGNATURE:
            raise ValueError("invalid ZIP data descriptor signature")
        if (DESCRIPTOR.unpack(read_exact(stream, DESCRIPTOR.size)) != expected
                or any(value not in (0, want) for value, want in zip(values, expected, strict=True))):
            raise ValueError("inconsistent ZIP data descriptor")
    elif end != limit or values != expected:
        raise ValueError("inconsistent ZIP local sizes or CRC")
    return body


def collision_key(path):
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", path).casefold())


def zip_members(stream, size, encoding):
    central, count = zip_envelope(stream, size)
    with zipfile.ZipFile(stream, metadata_encoding=encoding) as archive:
        infos = sorted(archive.infolist(), key=lambda info: info.header_offset)
        if len(infos) != count or (infos[0].header_offset if infos else central) != 0:
            raise ValueError("inconsistent ZIP directory or prefixed ZIP image")
        if sum(info.file_size for info in infos) > MAX_ORIGINALS:
            raise ValueError("ZIP originals exceed 128 MiB")
        graph, keys, explicit, members = {}, {}, set(), []
        offsets = [info.header_offset for info in infos] + [central]
        for info, limit in zip(infos, offsets[1:], strict=True):
            path, parts, directory = checked_name(info)
            if path in explicit:
                raise ValueError("duplicate ZIP entry")
            explicit.add(path)
            checked_extra(info.extra, info.orig_filename)
            body = member_offset(stream, info, limit, encoding)
            for depth in range(1, len(parts) + 1):
                name = "/".join(parts[:depth])
                value = ("directory", 0) if depth < len(parts) or directory else ("file", info.file_size)
                if keys.setdefault(collision_key(name), name) != name or graph.setdefault(name, value) != value:
                    raise ValueError("colliding ZIP paths or entry types")
                if len(graph) > MAX_ENTRIES:
                    raise ValueError("ZIP tree exceeds 8192 entries")
            members.append((path, directory, info, body))
    return graph, members


def copy_member(stream, info, offset, output):
    stream.seek(offset)
    remaining, plain, crc = info.compress_size, info.file_size, 0
    decoder = zlib.decompressobj(-zlib.MAX_WBITS) if info.compress_type == zipfile.ZIP_DEFLATED else None

    def write(data):
        nonlocal plain, crc
        if len(data) > plain:
            raise ValueError("ZIP member exceeds its declared length")
        output.write(data)
        plain -= len(data)
        crc = zlib.crc32(data, crc)

    while remaining:
        data = read_exact(stream, min(remaining, BUFFER))
        remaining -= len(data)
        if decoder is None:
            write(data)
        else:
            while data:
                write(decoder.decompress(data, min(BUFFER, plain + 1)))
                if decoder.unused_data:
                    raise ValueError("trailing data in ZIP Deflate member")
                data = decoder.unconsumed_tail
    if decoder is not None:
        while not decoder.eof:
            last = decoder.decompress(b"", min(BUFFER, plain + 1))
            if not last:
                break
            write(last)
        if not decoder.eof:
            raise ValueError("unterminated ZIP Deflate member")
    if plain or crc != info.CRC:
        raise ValueError("ZIP member size or CRC mismatch")


def run_core(cli, *args, fd=None):
    result = subprocess.run([cli, *args], capture_output=True, check=False, timeout=90,
                            pass_fds=() if fd is None else (fd,))
    if result.returncode:
        message = result.stderr.decode(errors="replace").strip()
        raise ValueError(f"Core {args[0]} failed: {message[:1024]}")
    return json.loads(result.stdout)


def listed_graph(cli, image, fd=None):
    graph = {}
    cursor = None
    while True:
        options = [] if cursor is None else [f"--after={cursor}"]
        page = run_core(cli, "list", image, "--limit=1000", "--json", *options, fd=fd)
        for row in page["entries"]:
            graph[row["path"]] = row["kind"], row["size"]
        if len(graph) > MAX_ENTRIES:
            raise ValueError("Core listing exceeds 8192 entries")
        next_cursor = page["next_cursor"]
        if next_cursor is None:
            return graph
        if cursor is not None and next_cursor <= cursor:
            raise ValueError("Core listing did not advance")
        cursor = next_cursor


def import_zip(cli, stream, size, encoding, work, output):
    graph, members = zip_members(stream, size, encoding)
    tree = work / "originals"
    tree.mkdir()
    for name, (kind, _) in sorted(graph.items()):
        if kind == "directory":
            (tree / name).mkdir(mode=0o700)
    dates = {name: ZIP_EPOCH for name in graph}
    for name, directory, info, offset in members:
        dates[name] = calendar.timegm(datetime(*info.date_time).timetuple())
        if directory:
            copy_member(stream, info, offset, io.BytesIO())
        else:
            with (tree / name).open("xb") as original:
                os.fchmod(original.fileno(), 0o600)
                copy_member(stream, info, offset, original)
    for name, stamp in dates.items():
        os.utime(tree / name, (stamp, stamp))
    created = work / "packed.aiarc"
    run_core(cli, "pack", tree, "--output", created, "--json")
    if listed_graph(cli, created) != graph:
        raise ValueError("staged archive paths or sizes changed during conversion")
    run_core(cli, "verify", created, "--full", "--json")
    with created.open("rb") as verified:
        shutil.copyfileobj(verified, output, BUFFER)
    return graph


def zip_info(path, name, directory):
    metadata = path.stat()
    timestamp = max(ZIP_EPOCH, min(ZIP_LAST, metadata.st_mtime_ns // 1_000_000_000))
    entry = zipfile.ZipInfo(name + ("/" if directory else ""), time.gmtime(timestamp)[:6])
    entry.create_system = 3
    entry.external_attr = ((stat.S_IFDIR | 0o755) << 16) | 0x10 if directory else (stat.S_IFREG | 0o644) << 16
    entry.compress_type = zipfile.ZIP_STORED if directory else zipfile.ZIP_DEFLATED
    return entry


def export_zip(cli, stream, work, output):
    fd = stream.fileno()
    file_path = f"/dev/fd/{fd}" if sys.platform == "darwin" else f"/proc/self/fd/{fd}"
    info = run_core(cli, "inspect", file_path, "--json", fd=fd)
    if (info["format_version"] != "0.1" or info["entry_count"] > MAX_ENTRIES
            or info["logical_size"] > MAX_ORIGINALS):
        raise ValueError("expected Basic 0.1 with at most 8192 entries and 128 MiB of originals")
    graph = listed_graph(cli, file_path, fd=fd)
    if len(graph) != info["entry_count"] or sum(size for _, size in graph.values()) != info["logical_size"]:
        raise ValueError("Core listing disagrees with the archive summary")
    tree = work / "originals"
    run_core(cli, "extract", file_path, "--output", tree, "--json", fd=fd)
    with zipfile.ZipFile(output, "w", allowZip64=False) as archive:
        for name, (kind, size) in sorted(graph.items()):
            path = tree / name
            directory = kind == "directory"
            if not (path.is_dir() if directory else path.is_file() and path.stat().st_size == size):
                raise ValueError("extracted entry does not match the Core listing")
            entry = zip_info(path, name, directory)
            if directory:
                archive.writestr(entry, b"")
            else:
                entry.file_size = size
                with path.open("rb") as original, archive.open(entry, "w") as member:
                    shutil.copyfileobj(original, member, BUFFER)
    size = output.tell()
    if size > MAX_IMAGE or zip_members(output, size, "ascii")[0] != graph:
        raise ValueError("exported ZIP exceeds the supported exchange profile")
    return graph


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aiarc", default="aiarc", help="existing Core CLI executable")
    subcommands = parser.add_subparsers(dest="operation", required=True)
    for operation in ("import", "export"):
        command = subcommands.add_parser(operation)
        if operation == "import":
            command.add_argument("--metadata-encoding", choices=("ascii", "utf-8", "cp437", "cp932"),
                                 default="ascii", help="encoding for names without the ZIP UTF-8 flag")
        command.add_argument("input", type=Path)
        command.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if sys.platform not in ("darwin", "linux"):
            raise ValueError("ZIP exchange requires macOS or Linux")
        if not args.output.name or args.output.name == "..":
            raise ValueError("an output file name is required")
        # Check input identity before linking the staged output into the destination.
        with new_output(absolute(args.output)) as output:
            with (image_input(args.input) as (stream, size),
                  tempfile.TemporaryDirectory(prefix="aiarc-zip-") as temporary):
                work = Path(temporary).resolve()
                if args.operation == "import":
                    graph = import_zip(args.aiarc, stream, size, args.metadata_encoding, work, output)
                else:
                    graph = export_zip(args.aiarc, stream, work, output)
        print(json.dumps({"schema_version": 1, "operation": args.operation, "entries": len(graph),
                          "files": sum(kind == "file" for kind, _ in graph.values()),
                          "original_bytes": sum(size for _, size in graph.values())}))
    except (ValueError, OSError, RuntimeError, struct.error, subprocess.SubprocessError,
            zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error) as error:
        print(f"zip-exchange: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
