"""Check private staging, no-clobber publication and recovery with synthetic bytes."""

import argparse
from contextlib import nullcontext
import ctypes
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time


common = runpy.run_path(str(Path(__file__).with_name("decrypt_interrupt.py")))
MIB = common["MIB"]
PASSPHRASE = common["PASSPHRASE"]
SENTINEL = common["SENTINEL"]
COMMAND_TIMEOUT = common["COMMAND_TIMEOUT"]
ATTEMPTS = 4
COLLISION = b"synthetic concurrent destination\n"


def capture_macos_stage(device, basic_prefix, complete_size):
    # Layouts from the installed macOS SDK's <sys/proc_info.h>.
    class Descriptor(ctypes.Structure):
        _fields_ = [("fd", ctypes.c_int32), ("kind", ctypes.c_uint32)]

    class VnodeFdInfo(ctypes.Structure):
        _fields_ = [("open_flags", ctypes.c_uint32), ("status", ctypes.c_uint32),
                    ("offset", ctypes.c_int64), ("type", ctypes.c_int32),
                    ("guard_flags", ctypes.c_uint32), ("dev", ctypes.c_uint32),
                    ("mode", ctypes.c_uint16), ("links", ctypes.c_uint16),
                    ("inode", ctypes.c_uint64), ("uid", ctypes.c_uint32),
                    ("gid", ctypes.c_uint32), ("times", ctypes.c_int64 * 8),
                    ("size", ctypes.c_int64), ("blocks", ctypes.c_int64),
                    ("blksize", ctypes.c_int32), ("flags", ctypes.c_uint32),
                    ("generation", ctypes.c_uint32), ("rdev", ctypes.c_uint32),
                    ("spare", ctypes.c_int64 * 2), ("vnode_type", ctypes.c_int32),
                    ("pad", ctypes.c_int32), ("fsid", ctypes.c_int32 * 2)]

    proc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    proc.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                                ctypes.c_void_p, ctypes.c_int]
    proc.proc_pidinfo.restype = ctypes.c_int
    proc.proc_pidfdinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_void_p, ctypes.c_int]
    proc.proc_pidfdinfo.restype = ctypes.c_int
    listing = (Descriptor * 64)()
    status = VnodeFdInfo()

    def observe(client):
        bytes_used = proc.proc_pidinfo(client.pid, 1, 0, listing, ctypes.sizeof(listing))
        if bytes_used <= 0:
            return None
        if bytes_used == ctypes.sizeof(listing) or bytes_used % ctypes.sizeof(Descriptor):
            raise RuntimeError("unexpected descriptor listing size")
        for entry in listing[:bytes_used // ctypes.sizeof(Descriptor)]:
            if entry.fd < 3 or entry.kind != 1:  # PROX_FDTYPE_VNODE
                continue
            read = proc.proc_pidfdinfo(client.pid, entry.fd, 1, ctypes.byref(status), ctypes.sizeof(status))
            if (read == ctypes.sizeof(status) and status.open_flags & 2  # FWRITE
                    and status.dev == device and status.uid == os.geteuid()
                    and status.links == 0 and stat.S_ISREG(status.mode)
                    and len(basic_prefix) <= status.size < complete_size):
                if stat.S_IMODE(status.mode) != 0o600:
                    raise RuntimeError("writable unnamed APFS file mode is not 0600")
                return {"method": "proc_pidfdinfo", "bytes": status.size, "links": 0,
                        "mode": "0600", "prefix_compared": False}
        return None

    return observe


def capture_linux_stage(device, basic_prefix, complete_size):
    def observe(client):
        directory = Path(f"/proc/{client.pid}/fd")
        try:
            descriptors = list(directory.iterdir())
        except FileNotFoundError:
            return None
        for descriptor in descriptors:
            if int(descriptor.name) < 3:
                continue
            try:
                info = descriptor.stat()
                if (info.st_nlink != 0 or info.st_dev != device or info.st_uid != os.geteuid()
                        or not stat.S_ISREG(info.st_mode)
                        or not len(basic_prefix) <= info.st_size < complete_size):
                    continue
                with descriptor.open("rb") as stream:
                    observed = common["file_info"](stream, info)
                    if not len(basic_prefix) <= observed.st_size < complete_size:
                        continue
                    if stream.read(len(basic_prefix)) != basic_prefix:
                        raise RuntimeError("unnamed Linux staging prefix does not match the source")
                if stat.S_IMODE(info.st_mode) != 0o600:
                    raise RuntimeError("unnamed Linux file mode is not 0600")
                return {"method": "proc-fd", "bytes": observed.st_size, "links": 0,
                        "mode": "0600", "prefix_compared": True}
            except FileNotFoundError:
                continue
        return None

    return observe


def capture_windows_stage(folder, basic_prefix, complete_size, inspect_residue):
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileSizeEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_int64)]
    kernel.GetFileSizeEx.restype = wintypes.BOOL
    kernel.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                wintypes.LPDWORD, ctypes.c_void_p]
    kernel.ReadFile.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL

    def observe(_client):
        stages = [p for p in folder.iterdir() if p.name.startswith(".aiarc-decrypt-")]
        if len(stages) > 1:
            raise RuntimeError("more than one Windows staging candidate")
        if not stages:
            return None
        path, = stages
        try:
            common["regular_stage"](path)
        except FileNotFoundError:
            return None
        # FILE_SHARE_READ|WRITE|DELETE permits observation without extending the
        # lifetime of the stage beyond this probe, which closes before any kill.
        handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            error = ctypes.get_last_error()
            if error in (2, 3, 5, 32, 303):
                return None
            raise ctypes.WinError(error)
        try:
            length = ctypes.c_int64()
            if not kernel.GetFileSizeEx(handle, ctypes.byref(length)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not len(basic_prefix) <= length.value < complete_size:
                return None
            prefix = ctypes.create_string_buffer(len(basic_prefix))
            count = wintypes.DWORD()
            if not kernel.ReadFile(handle, prefix, len(prefix), ctypes.byref(count), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if count.value != len(prefix) or prefix.raw != basic_prefix:
                raise RuntimeError("NTFS staging prefix does not match the source")
            evidence = {"method": "GetFileSizeEx+ReadFile", "bytes": length.value, "links": 1,
                        "mode": None, "prefix_compared": True}
            if inspect_residue is not None:
                try:
                    evidence["stage_acl"] = inspect_residue(path)
                except OSError as error:
                    if getattr(error, "winerror", None) in (2, 3, 5, 32, 303):
                        return None
                    raise
            return evidence
        finally:
            kernel.CloseHandle(handle)

    return observe


def run_live(cli, sealed, final, observe_stage, mode):
    argv = [cli, "protect", "decrypt", sealed, "--output", final, "--passphrase-stdin"]
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as child:
        try:
            child.stdin.write(PASSPHRASE)
            child.stdin.close()
            deadline = time.monotonic() + COMMAND_TIMEOUT
            while child.poll() is None:
                if time.monotonic() >= deadline:
                    raise RuntimeError("staging did not appear before deadline")
                live = observe_stage(child)
                if live is None or os.path.lexists(final):
                    time.sleep(0.001)
                    continue
                if os.name != "nt":
                    if not common["stop_posix"](child):
                        break
                    live = observe_stage(child)
                    if live is None or os.path.lexists(final):
                        child.send_signal(signal.SIGCONT)
                        break
                if mode == "kill":
                    child.kill()
                    code = child.wait(timeout=10)
                    if code == (1 if os.name == "nt" else -signal.SIGKILL):
                        return live, code
                    break
                try:
                    with final.open("xb") as destination:
                        destination.write(COLLISION)
                except FileExistsError:
                    # The Windows writer can publish between observation and this create.
                    if os.name != "nt":
                        raise
                    break
                if os.name != "nt":
                    child.send_signal(signal.SIGCONT)
                code = child.wait(timeout=COMMAND_TIMEOUT)
                if code != 7:
                    raise RuntimeError(f"late output competitor should produce exit 7, got {code}")
                return live, code
            if child.wait(timeout=COMMAND_TIMEOUT) != 0:
                raise RuntimeError(f"decrypt exited before live check with status {child.returncode}")
            return None, 0
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


def trial(cli, workspace, sealed, basic_prefix, basic_size, expected_hash, mode, inspect_residue):
    for attempt in range(1, ATTEMPTS + 1):
        folder = workspace / f"{mode}-{attempt}"
        folder.mkdir(mode=0o777 if os.name == "nt" else 0o700)
        sentinel = folder / "keep.txt"
        sentinel.write_bytes(SENTINEL)
        final = folder / "restored.aiarc"
        if os.name == "nt":
            observe = capture_windows_stage(folder, basic_prefix, basic_size, inspect_residue)
        elif sys.platform == "darwin":
            observe = capture_macos_stage(folder.stat().st_dev, basic_prefix, basic_size)
        else:
            observe = capture_linux_stage(folder.stat().st_dev, basic_prefix, basic_size)
        live, code = run_live(cli, sealed, final, observe, mode)
        if sentinel.read_bytes() != SENTINEL:
            raise RuntimeError("unrelated file changed during the trial")
        inventory = set(folder.iterdir())
        if live is None:
            if inventory != {sentinel, final} or common["digest"](final) != expected_hash:
                raise RuntimeError("completed timing attempt did not publish the expected archive")
            final.unlink()
            continue
        if mode == "late-competitor":
            if inventory != {sentinel, final} or final.read_bytes() != COLLISION:
                raise RuntimeError("late competitor bytes changed or stage remained")
            return final, {"attempt": attempt, "observed": live, "exit_code": code,
                           "competitor_bytes_preserved": True, "no_named_stage": True}
        if inventory == {sentinel, final} and common["digest"](final) == expected_hash:
            # The final copy committed immediately before termination. Try to hit mid-write.
            final.unlink()
            continue
        if inventory != {sentinel} or os.path.lexists(final):
            raise RuntimeError("forced termination left a named stage or incomplete final output")
        return final, {"attempt": attempt, "observed": live, "exit_code": code,
                       "method": "TerminateProcess" if os.name == "nt" else "SIGSTOP+SIGKILL",
                       "named_plaintext_leftover_bytes": 0, "no_final_output": True,
                       "unrelated_sentinel_unchanged": True}
    raise RuntimeError(f"all {ATTEMPTS} trial attempts missed partial staging for {mode}")


def evaluate(cli, work, *, mib=192, inspect_residue=None):
    cli = Path(cli).resolve(strict=True)
    work = Path(work)
    info = work.lstat()
    if not stat.S_ISDIR(info.st_mode) or common["is_reparse"](info) or any(work.iterdir()):
        raise RuntimeError("an empty physical work directory is required")
    if os.name != "nt" and stat.S_IMODE(info.st_mode) & 0o077:
        raise RuntimeError("the work directory must not permit group or other access")
    if not 16 <= mib <= 384:
        raise ValueError("test corpus must be 16–384 MiB")
    if shutil.disk_usage(work).free < (4 * mib + 64) * MIB:
        raise RuntimeError("insufficient free space for disposable decryption fixtures")
    work = work.resolve(strict=True)
    private = (nullcontext(work) if os.name == "nt" else
               tempfile.TemporaryDirectory(prefix="decrypt-mitigation-", dir=work))
    with private as name:
        workspace = Path(name).resolve(strict=True)
        raw_hash, basic, sealed = common["prepare"](cli, workspace, mib)
        basic_hash, sealed_hash = common["digest"](basic), common["digest"](sealed)
        basic_size = basic.stat().st_size
        with basic.open("rb") as file:
            prefix = file.read(128)
        final, interruption = trial(cli, workspace, sealed, prefix, basic_size, basic_hash, "kill",
                                    inspect_residue)
        sentinel = final.with_name("keep.txt")
        decrypt = ("protect", "decrypt", sealed, "--output", final, "--passphrase-stdin")
        common["run"](cli, *decrypt, secret=PASSPHRASE)
        actual = common["digest"](final)
        verified = json.loads(common["run"](cli, "verify", final, "--full", "--json").stdout)
        restored = common["payload_digest"](cli, final)
        if actual != basic_hash or restored != raw_hash or verified["verified"] != "full":
            raise RuntimeError("retry output did not match the archive and original payload")
        existing = common["run"](cli, *decrypt, secret=PASSPHRASE, expected=7)
        if (set(final.parent.iterdir()) != {sentinel, final} or sentinel.read_bytes() != SENTINEL
                or common["digest"](final) != actual):
            raise RuntimeError("pre-existing output or sentinel changed on retry")
        _, competitor = trial(cli, workspace, sealed, prefix, basic_size, basic_hash,
                              "late-competitor", inspect_residue)
        if common["digest"](basic) != basic_hash or common["digest"](sealed) != sealed_hash:
            raise RuntimeError("a test input changed")
        return {"schema_version": 1, "status": "passed", "platform": platform.platform(),
                "cli_sha256": common["digest"](cli),
                "synthetic": {"seed": common["SEED"], "raw_bytes": mib * MIB, "raw_sha256": raw_hash},
                "archives": {"basic_bytes": basic_size, "basic_sha256": basic_hash,
                             "encrypted_bytes": sealed.stat().st_size,
                             "encrypted_sha256": sealed_hash, "input_unchanged": True},
                "interruption": interruption,
                "retry": {"same_destination": True, "full_verify": True,
                          "restored_archive_sha256": actual, "original_file_sha256": restored,
                          "existing_destination_exit_code": existing.returncode,
                          "existing_bytes_preserved": True, "no_named_stage": True},
                "late_competitor": competitor}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--json", required=True, type=Path)
    parser.add_argument("--mib", type=int, default=192)
    parser.add_argument("--work-parent", type=Path)
    options = parser.parse_args()
    if os.name == "nt":
        parser.error("native Windows requires the isolated NTFS probe wrapper")
    if os.path.lexists(options.json):
        parser.error("receipt output must be a new path")
    with tempfile.TemporaryDirectory(prefix="aiarc-decrypt-mitigation-", dir=options.work_parent) as work:
        result = evaluate(options.cli, Path(work), mib=options.mib)
    data = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    with options.json.open("x", encoding="utf-8") as output:
        output.write(data)
    print(data, end="")


if __name__ == "__main__":
    main()
