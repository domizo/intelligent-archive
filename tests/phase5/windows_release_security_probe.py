"""Check the reviewed protected-search binary on the designated fixed NTFS host."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import runpy
import subprocess
import sys
import tempfile
import time


JOB = "windows-release-security-native"
CLI = "aiarc.exe"
SEALED = "macos.sealed.aiarc"
REFERENCE = "macos-reference.json"
ENVIRONMENT_PROBE = "phase3_probe.py"
# The passphrase of the existing public, synthetic interoperability fixture.
VECTOR_LINE = "Public vector · テスト\n".encode("utf-8")
SHARING_VIOLATION = 32
ACCESS = {"read": 0x80000000, "write": 0x40000000, "delete": 0x00010000}
SHARE_ALL = 0x1 | 0x2 | 0x4  # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
INVALID_HANDLE = ctypes.c_void_p(-1).value
READ_ONLY_SHARING = {"read": 0, "write": SHARING_VIOLATION, "delete": SHARING_VIOLATION}
UNRESTRICTED = dict.fromkeys(ACCESS, 0)
PREFLIGHT = {
    "query-limit": ("q" * 257, (), 6, "resource limit: query bytes or top_k"),
    "filter-policy": ("galaxy", ("--min-size", "2", "--max-size", "1"), 7,
                      "safety policy: invalid search filter"),
}


class FileAccess:
    def __init__(self, path):
        self.path = str(path)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.create = kernel.CreateFileW
        self.create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        self.create.restype = wintypes.HANDLE
        self.close = kernel.CloseHandle
        self.close.argtypes = (wintypes.HANDLE,)
        self.close.restype = wintypes.BOOL

    @contextmanager
    def open_with_access(self, mode):
        # OPEN_EXISTING and share-all test access without writing or marking the file for deletion.
        handle = self.create(self.path, ACCESS[mode], SHARE_ALL, None,
                             OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
        if handle == INVALID_HANDLE:
            yield ctypes.get_last_error()
            return
        try:
            yield 0
        finally:
            if not self.close(handle):
                raise ctypes.WinError(ctypes.get_last_error())

    def open_status(self, mode):
        with self.open_with_access(mode) as status:
            return status

    def check_all(self):
        return {mode: self.open_status(mode) for mode in ACCESS}


def digest(data):
    return sha256(data).hexdigest()


def check_manifest_files(kit, manifest):
    files = manifest["files"]
    assert {SEALED, REFERENCE, CLI, ENVIRONMENT_PROBE, Path(__file__).name} <= files.keys()
    assert manifest["windows_cli_sha256"] == files[CLI]
    for name, expected in files.items():
        path = PurePosixPath(name)
        assert (not path.is_absolute() and path.parts and path.as_posix() == name
                and ".." not in path.parts and "\\" not in name and ":" not in name), name
        member = kit.joinpath(*path.parts)
        assert member.resolve(strict=True).is_relative_to(kit), name
        assert digest(member.read_bytes()) == expected, name


@contextmanager
def search_process(cli, archive, work, environment, query, *options):
    with subprocess.Popen([cli, "protect", "search", archive, query, "--mode", "fulltext", "--json",
                           "--passphrase-stdin", *options], cwd=work, env=environment,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)


def wait_for_shared_reader(access, process):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"the protected reader exited before holding the input ({process.returncode})")
        status = access.open_status("write")
        if status == SHARING_VIOLATION:
            return
        if status:
            raise RuntimeError(f"unexpected status while checking reader sharing ({status})")
        time.sleep(0.02)
    raise RuntimeError("the protected reader did not reach the read-only sharing state")


def unlocked_result(process, expected):
    stdout, stderr = process.communicate(input=VECTOR_LINE, timeout=40)
    assert process.returncode == 0 and not stderr, "valid protected search did not complete"
    result = json.loads(stdout)
    assert result == expected, "Windows output differs from the Mac-authored reference"
    return result


def rejection_before_stdin(process, code):
    # Use wait(), not communicate(): sending no bytes and keeping this pipe open is the control.
    observed = process.wait(timeout=12)
    assert process.stdin is not None and not process.stdin.closed
    stdout, stderr = process.stdout.read(), process.stderr.read()
    if observed != code or stdout:
        raise RuntimeError(f"expected early rejection {code}, observed {observed}, stdout {len(stdout)} bytes")
    diagnostic = json.loads(stderr)
    assert diagnostic["schema_version"] == 1 and diagnostic["error"]["code"] == code
    return {"exit_code": observed, "stdout_bytes": len(stdout), "stdin_open": True,
            "diagnostic": diagnostic}


def verify(kit, work, reference, receipt):
    scratch = work / "scratch"
    scratch.mkdir()
    environment = dict(os.environ, TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch))
    cli, archive = kit / CLI, kit / SEALED
    access = FileAccess(archive)
    english, japanese = (reference["queries"][name] for name in ("english", "japanese"))

    def search(query, *options):
        return search_process(cli, archive, work, environment, query, *options)

    sharing = receipt["sharing"] = {"baseline": access.check_all()}
    assert sharing["baseline"] == UNRESTRICTED, sharing["baseline"]
    receipt["checks"].append("baseline-access")

    with search(english["query"]) as holder:
        wait_for_shared_reader(access, holder)
        sharing["active"] = access.check_all()
        assert sharing["active"] == READ_ONLY_SHARING, sharing["active"]
        receipt["checks"].append("active-sharing")
        with search(japanese["query"]) as companion:
            second = unlocked_result(companion, japanese["expected"])
        assert holder.poll() is None and not holder.stdin.closed
        assert access.check_all() == READ_ONLY_SHARING
        first = unlocked_result(holder, english["expected"])
    receipt["queries"] = {"english": first, "japanese": second}
    sharing.update(concurrent_match=True, holder_match=True)
    receipt["checks"].append("concurrent-search")

    sharing["released"] = access.check_all()
    assert sharing["released"] == UNRESTRICTED, sharing["released"]
    receipt["checks"].append("handle-release")

    sharing["preexisting"] = {}
    for mode in ("write", "delete"):
        with access.open_with_access(mode) as status:
            assert status == 0
            with search(english["query"]) as blocked_by_handle:
                result = rejection_before_stdin(blocked_by_handle, 5)
            assert result["diagnostic"]["error"]["message"].endswith("(os error 32)")
            sharing["preexisting"][mode] = result["exit_code"]

    receipt["preflight"] = {}
    # A valid call above fails at file-open under this condition. Invalid requests must
    # return their policy error even while the input is held, with no passphrase supplied.
    with access.open_with_access("write") as status:
        assert status == 0
        for label, (query, options, code, diagnostic) in PREFLIGHT.items():
            with search(query, *options) as invalid:
                result = rejection_before_stdin(invalid, code)
            assert result["diagnostic"]["error"]["message"] == diagnostic
            receipt["preflight"][label] = result
            receipt["checks"].append(f"preflight-{label}")
    assert access.check_all() == UNRESTRICTED
    assert set(work.iterdir()) == {scratch} and not any(scratch.iterdir())


def main():
    if not __debug__:
        raise RuntimeError("verification requires unoptimized Python")
    kit = Path(__file__).resolve().parent
    results = kit / "results"
    receipt = {"schema_version": 1, "job": JOB, "status": "failed", "checks": []}
    stage = "manifest"
    try:
        manifest_bytes = (kit / "manifest.json").read_bytes()
        receipt["manifest_sha256"] = digest(manifest_bytes)
        manifest = json.loads(manifest_bytes)
        assert manifest["schema_version"] == 1 and manifest["target"] == "x86_64-pc-windows-gnullvm"
        check_manifest_files(kit, manifest)
        receipt["binaries"] = {CLI: manifest["files"][CLI]}
        receipt["fixtures"] = {name: manifest["files"][name] for name in (SEALED, REFERENCE)}

        stage = "native_environment"
        environment = runpy.run_path(str(kit / ENVIRONMENT_PROBE))["environment"](kit / SEALED, False)
        assert (environment["filesystem"], environment["drive_type"]) == ("NTFS", 3)
        receipt["environment"] = environment
        reference = json.loads((kit / REFERENCE).read_bytes())
        assert reference["schema_version"] == 1

        stage = "sharing_and_preflight"
        entries = set(kit.iterdir())
        with tempfile.TemporaryDirectory(dir=kit, prefix="release-security-native-") as temp:
            verify(kit, Path(temp), reference, receipt)
        stage = "input_and_residue_check"
        check_manifest_files(kit, manifest)
        assert set(kit.iterdir()) == entries and (kit / "manifest.json").read_bytes() == manifest_bytes
        receipt["checks"].append("read-only-artifacts")
        receipt.update(inputs_unchanged=True, status="passed")
        print(f"{len(receipt['checks'])} Windows native release-security checks passed")
    except Exception as error:
        receipt.update(failed_stage=stage, error_type=type(error).__name__)
        if isinstance(error, RuntimeError):
            receipt["error"] = str(error)[:240]
        print(f"Windows native release-security checks failed at {stage} ({type(error).__name__})")
    finally:
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        with (results / "receipt.json").open("x", encoding="utf-8") as output:
            json.dump(receipt, output, ensure_ascii=False, indent=2)
            output.write("\n")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
