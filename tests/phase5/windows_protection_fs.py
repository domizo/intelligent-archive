"""Check protected archive outputs using a new, private directory on native NTFS."""

import argparse
from contextlib import ExitStack
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time


PASSWORD = b"Public Windows protection filesystem test\n"
VECTOR_PASSWORD = "Public vector · テスト\n".encode()
HEADER_LEN = 96
BLOCK_LEN = 256 << 10
TAG_LEN = 16
STAGE_PREFIX = ".aiarc-protection-"
TIMEOUT = 120

def require(condition, label):
    if not condition:
        raise RuntimeError(label)


class Win32Failure(RuntimeError):
    def __init__(self, operation, code=None):
        self.operation = operation
        self.code = ctypes.get_last_error() if code is None else code
        super().__init__(f"{operation} returned Win32 error {self.code}")


def native_api(module, name, result, *args):
    function = getattr(module, name)
    function.argtypes = args
    function.restype = result
    return function


def checked(result, operation):
    if not result:
        raise Win32Failure(operation)


class SecurityAttributes(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p),
                ("inherit_handle", wintypes.BOOL)]


class AclSize(ctypes.Structure):
    _fields_ = [("ace_count", wintypes.DWORD), ("bytes_in_use", wintypes.DWORD),
                ("bytes_free", wintypes.DWORD)]


class AceHeader(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("size", wintypes.WORD)]


class NativeNtfs:
    def __init__(self):
        self.kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
        self.security = ctypes.WinDLL("advapi32.dll", use_last_error=True)
        self.local_free = native_api(self.kernel, "LocalFree", ctypes.c_void_p, ctypes.c_void_p)
        self.close = native_api(self.kernel, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
        self._token_user = self._read_token_user()
        # TOKEN_USER starts with SID_AND_ATTRIBUTES, whose first field is PSID.
        self.sid = ctypes.c_void_p.from_buffer(self._token_user).value
        require(self.sid is not None, "current token has no user SID")

    def _read_token_user(self):
        process = native_api(self.kernel, "GetCurrentProcess", wintypes.HANDLE)
        open_token = native_api(self.security, "OpenProcessToken", wintypes.BOOL,
                                wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
        get_token = native_api(self.security, "GetTokenInformation", wintypes.BOOL,
                               wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                               ctypes.POINTER(wintypes.DWORD))
        token = wintypes.HANDLE()
        checked(open_token(process(), 0x8, ctypes.byref(token)), "OpenProcessToken(TOKEN_QUERY)")
        try:
            size = wintypes.DWORD()
            get_token(token, 1, None, 0, ctypes.byref(size))  # TokenUser, size probe.
            require(0 < size.value <= 65536, "invalid TokenUser size")
            output = ctypes.create_string_buffer(size.value)
            checked(get_token(token, 1, output, size.value, ctypes.byref(size)),
                    "GetTokenInformation(TokenUser)")
            return output
        finally:
            self.close(token)

    def check_volume(self, path):
        get_root = native_api(self.kernel, "GetVolumePathNameW", wintypes.BOOL,
                              wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        get_volume = native_api(self.kernel, "GetVolumeInformationW", wintypes.BOOL,
                                wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
                                wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD,
                                wintypes.LPWSTR, wintypes.DWORD)
        get_type = native_api(self.kernel, "GetDriveTypeW", wintypes.UINT, wintypes.LPCWSTR)
        root = ctypes.create_unicode_buffer(32768)
        fs = ctypes.create_unicode_buffer(256)
        flags = wintypes.DWORD()
        checked(get_root(str(path), root, len(root)), "GetVolumePathNameW")
        checked(get_volume(root.value, None, 0, None, None, ctypes.byref(flags), fs, len(fs)),
                "GetVolumeInformationW")
        # DRIVE_FIXED and FILE_PERSISTENT_ACLS.
        require(get_type(root.value) == 3 and fs.value == "NTFS" and flags.value & 0x8,
                "fixed NTFS with persistent ACLs required")

    def create_private(self, path):
        sid_string = native_api(self.security, "ConvertSidToStringSidW", wintypes.BOOL,
                               ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        make_sd = native_api(self.security, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                             wintypes.BOOL, wintypes.LPCWSTR, wintypes.DWORD,
                             ctypes.POINTER(ctypes.c_void_p), wintypes.LPDWORD)
        mkdir = native_api(self.kernel, "CreateDirectoryW", wintypes.BOOL,
                           wintypes.LPCWSTR, ctypes.POINTER(SecurityAttributes))
        sid_text, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
        checked(sid_string(self.sid, ctypes.byref(sid_text)), "ConvertSidToStringSidW")
        try:
            # Protected DACL, current user Full Access, inheritable to files and folders.
            # The new directory gets its normal owner from the token; no owner change is requested.
            sddl = f"D:P(A;OICI;FA;;;{ctypes.wstring_at(sid_text)})"
            checked(make_sd(sddl, 1, ctypes.byref(descriptor), None),
                    "ConvertStringSecurityDescriptorToSecurityDescriptorW")
            attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor.value, False)
            checked(mkdir(str(path), ctypes.byref(attributes)), "CreateDirectoryW(private DACL)")
        finally:
            self.local_free(sid_text)
            if descriptor:
                self.local_free(descriptor)

    def dacl(self, path):
        pointers = ctypes.POINTER(ctypes.c_void_p)
        get_security = native_api(self.security, "GetNamedSecurityInfoW", wintypes.DWORD,
                                  wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
                                  pointers, pointers, pointers, pointers, pointers)
        get_control = native_api(self.security, "GetSecurityDescriptorControl", wintypes.BOOL,
                                 ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), wintypes.LPDWORD)
        get_acl = native_api(self.security, "GetAclInformation", wintypes.BOOL,
                             ctypes.c_void_p, ctypes.POINTER(AclSize), wintypes.DWORD, ctypes.c_int)
        get_ace = native_api(self.security, "GetAce", wintypes.BOOL,
                             ctypes.c_void_p, wintypes.DWORD, pointers)
        equal_sid = native_api(self.security, "EqualSid", wintypes.BOOL,
                               ctypes.c_void_p, ctypes.c_void_p)
        dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
        # SE_FILE_OBJECT = 1; DACL_SECURITY_INFORMATION = 4. No owner/SACL access is needed.
        code = get_security(str(path), 1, 4, None, None, ctypes.byref(dacl), None,
                            ctypes.byref(descriptor))
        if code:
            raise Win32Failure("GetNamedSecurityInfoW(DACL)", code)
        try:
            require(bool(dacl), "object has no non-null DACL")
            control, revision, size = wintypes.WORD(), wintypes.DWORD(), AclSize()
            checked(get_control(descriptor, ctypes.byref(control), ctypes.byref(revision)),
                    "GetSecurityDescriptorControl")
            checked(get_acl(dacl, ctypes.byref(size), ctypes.sizeof(size), 2), "GetAclInformation")
            current_only = inherited_only = size.ace_count > 0
            for index in range(size.ace_count):
                ace = ctypes.c_void_p()
                checked(get_ace(dacl, index, ctypes.byref(ace)), "GetAce")
                header = AceHeader.from_address(ace.value)
                # ACCESS_ALLOWED_ACE has the SID after its header and 32-bit access mask.
                current_only &= (header.kind == 0 and header.size >= 16
                                 and bool(equal_sid(self.sid, ace.value + 8)))
                inherited_only &= bool(header.flags & 0x10)  # INHERITED_ACE.
            return {"protected": bool(control.value & 0x1000), "inherited_only": inherited_only,
                    "current_user_only": current_only, "ace_count": size.ace_count}
        finally:
            self.local_free(descriptor)


def run(cli, *args, password=None, code=0):
    argv = [cli, *args]
    if password is not None:
        argv.append("--passphrase-stdin")
    result = subprocess.run(argv, input=password, capture_output=True, timeout=TIMEOUT)
    label = " ".join(args[:2]) if args[0] in ("protect", "signature") else args[0]
    require(result.returncode == code, f"{label}: returned {result.returncode}, expected {code}")
    return result.stdout, result.stderr


def digest(path):
    result = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            result.update(block)
    return result.hexdigest()


def private_acl(cli, fixtures, work, ntfs, stages):
    archive = fixtures / "protection-0.3-basic.aiarc"
    plain = work / "decrypted.aiarc"
    extracted = work / "extracted"
    key = work / "private.aiarckey"

    def decrypt():
        run(cli, "protect", "decrypt", archive, "--output", plain, password=VECTOR_PASSWORD)
        require(digest(plain) == digest(fixtures / "basic-0.1.aiarc"), "decrypted fixture comparison")
        return [plain.name]

    def extract():
        run(cli, "protect", "extract", archive, "--output", extracted, password=VECTOR_PASSWORD)
        paths = sorted(extracted.rglob("*"))
        require(any(path.is_file() for path in paths), "extracted tree")
        for path in paths:
            if path.is_file():
                original, _ = run(cli, "read", fixtures / "basic-0.1.aiarc", "--path",
                                  path.relative_to(extracted).as_posix())
                require(path.read_bytes() == original, "protected extraction original comparison")
        return [extracted.name, *(str(path.relative_to(work)) for path in paths)]

    def keygen():
        run(cli, "signature", "keygen", "--output", key, password=PASSWORD)
        require(key.stat().st_size == 144 and key.read_bytes()[16] == 2, "encrypted signing seed output")
        return [key.name]

    names = ["."]
    for label, operation in (("check_decrypted_archive", decrypt), ("check_extracted_paths", extract),
                             ("check_encrypted_key", keygen)):
        names.extend(record_stage(stages, label, operation) or ())

    dacl = {}
    for name in names:
        label = "enumerate_parent_dacl" if name == "." else "enumerate_dacl:" + name

        def inspect():
            rule = ntfs.dacl(work / name)
            require(rule["current_user_only"], "DACL includes a permission outside the current user")
            if name == ".":
                require(rule["protected"] and not rule["inherited_only"], "private parent DACL")
            else:
                require(rule["inherited_only"] and not rule["protected"], "private output inherits parent DACL")
            return rule

        rule = record_stage(stages, label, inspect)
        if rule:
            dacl[name] = rule
    return dacl


def synthetic_envelope(cli, work):
    source = work / "synthetic"
    source.mkdir()
    rng = random.Random(47850)
    payload = source / "generated.bin"
    with payload.open("xb") as output:
        for _ in range(48):
            output.write(rng.randbytes(1 << 20))
    plain = work / "synthetic.aiarc"
    sealed = work / "synthetic-protected.aiarc"
    run(cli, "pack", source, "--output", plain, "--compression", "fast")
    run(cli, "protect", "encrypt", plain, "--output", sealed, password=PASSWORD)
    require(sealed.stat().st_size > 32 << 20, "synthetic payload unexpectedly small")
    return plain, sealed


def spawn_decrypt(children, cli, archive, destination):
    proc = children.enter_context(subprocess.Popen(
        [cli, "protect", "decrypt", archive, "--output", destination, "--passphrase-stdin"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
    children.callback(stop, proc)
    return proc


def stop(proc):
    if proc.poll() is None:
        proc.kill()
        proc.wait(timeout=10)


def provide_password(proc):
    proc.stdin.write(PASSWORD)
    proc.stdin.close()
    proc.stdin = None


def live_stage_size_reader():
    if os.name != "nt":
        return lambda item: item.stat(follow_symlinks=False).st_size
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    open_file = native_api(kernel, "CreateFileW", wintypes.HANDLE, wintypes.LPCWSTR,
                           wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                           wintypes.DWORD, wintypes.HANDLE)
    size_file = native_api(kernel, "GetFileSizeEx", wintypes.BOOL, wintypes.HANDLE,
                           ctypes.POINTER(ctypes.c_longlong))
    close = native_api(kernel, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)

    def size(item):
        # Directory enumeration can show the initial zero length until the writer closes.
        # Share delete as well as read/write so observation cannot prevent cleanup.
        handle = open_file(item.path, 0x80, 7, None, 3, 0, None)
        if handle == ctypes.c_void_p(-1).value:
            return 0
        try:
            length = ctypes.c_longlong()
            return length.value if size_file(handle, ctypes.byref(length)) else 0
        finally:
            close(handle)

    return size


def stage_sizes(work, size_reader):
    sizes = []
    with os.scandir(work) as entries:
        for item in entries:
            if item.name.startswith(STAGE_PREFIX):
                try:
                    sizes.append(size_reader(item))
                except (FileNotFoundError, PermissionError):
                    continue
    return sizes


def no_named_stages(work):
    return not any(path.name.startswith(STAGE_PREFIX) for path in work.iterdir())


def watch_staging(children, work):
    count = peak = 0
    deadline = time.monotonic() + TIMEOUT
    size_reader = live_stage_size_reader()
    while any(child.poll() is None for child in children):
        require(time.monotonic() < deadline, "decrypt child exceeded timeout")
        sizes = stage_sizes(work, size_reader)
        count = max(count, len(sizes))
        peak = max(peak, *sizes, 0)
        time.sleep(0.001)
    return count, peak


def corrupt_block(source, target, block):
    encoded = bytearray(source.read_bytes())
    offset = HEADER_LEN + block * (BLOCK_LEN + TAG_LEN)
    encoded[offset] ^= 1
    target.write_bytes(encoded)


def authenticated_failure(cli, work, archive):
    with archive.open("rb") as source:
        header = source.read(HEADER_LEN)
    plain_len = int.from_bytes(header[24:32], "little")
    block_count = (plain_len + BLOCK_LEN - 1) // BLOCK_LEN
    require(block_count > 128, "insufficient authenticated records")
    cases = {}
    for label, index in (("middle", block_count // 2), ("last", block_count - 1)):
        bad = work / f"{label}-damaged.aiarc"
        output = work / f"{label}-unpublished.aiarc"
        corrupt_block(archive, bad, index)
        if label == "middle":
            run(cli, "protect", "list", bad, password=PASSWORD)
        with ExitStack() as children:
            proc = spawn_decrypt(children, cli, bad, output)
            provide_password(proc)
            count, peak = watch_staging([proc], work)
            stdout, stderr = proc.communicate(timeout=10)
        require(proc.returncode == 3 and not stdout and b"authentication failed" in stderr,
                f"{label} block authentication rejection")
        require(not output.exists() and no_named_stages(work), f"{label} block output cleanup")
        cases[label] = {"block_index": index, "exit_code": proc.returncode,
                        "staging_seen": count != 0, "peak_staging_bytes_observed": peak,
                        "destination_absent": True, "staging_removed": True}
    return cases


def output_race(cli, work, plain, archive):
    output = work / "race.aiarc"
    with ExitStack() as children:
        processes = [spawn_decrypt(children, cli, archive, output) for _ in range(2)]
        for proc in processes:
            provide_password(proc)
        count, peak = watch_staging(processes, work)
        for proc in processes:
            proc.communicate(timeout=10)
    codes = sorted(proc.returncode for proc in processes)
    require(codes == [0, 7], "concurrent protected decryption must have exactly one winner")
    expected = digest(plain)
    require(digest(output) == expected and no_named_stages(work), "race winner bytes or cleanup")
    run(cli, "protect", "decrypt", archive, "--output", output, password=PASSWORD, code=7)
    require(digest(output) == expected and no_named_stages(work), "preexisting output preservation")
    return {"exit_codes": codes, "max_named_stages_observed": count, "peak_staging_bytes_observed": peak,
            "winner_sha256": expected, "existing_bytes_preserved": True, "staging_removed": True}


class Coord(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short)]


class ScreenInfo(ctypes.Structure):
    _fields_ = [("size", Coord), ("cursor", Coord), ("attributes", wintypes.WORD),
                ("window", ctypes.c_short * 4), ("maximum", Coord)]


class KeyEvent(ctypes.Structure):
    _fields_ = [("down", wintypes.BOOL), ("repeat", wintypes.WORD),
                ("virtual_key", wintypes.WORD), ("scan_code", wintypes.WORD),
                ("character", wintypes.WCHAR), ("control_state", wintypes.DWORD)]


class InputRecord(ctypes.Structure):
    # The Win32 INPUT_RECORD union is 16 bytes on Windows; only KEY_EVENT is used.
    _fields_ = [("event_type", wintypes.WORD), ("key", KeyEvent)]


def console_test(cli, fixture, output):
    # Runs only in a separate CREATE_NEW_CONSOLE process. The prompt is polled from
    # that console's screen buffer and is never included in the returned evidence.
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    void = ctypes.c_void_p
    dword = wintypes.DWORD
    handle = wintypes.HANDLE
    word_ptr = ctypes.POINTER(dword)
    api = {
        "CreateFileW": (handle, [wintypes.LPCWSTR, dword, dword, void, dword, dword, handle]),
        "CloseHandle": (wintypes.BOOL, [handle]),
        "GetConsoleMode": (wintypes.BOOL, [handle, word_ptr]),
        "SetConsoleMode": (wintypes.BOOL, [handle, dword]),
        "GetConsoleScreenBufferInfo": (wintypes.BOOL, [handle, ctypes.POINTER(ScreenInfo)]),
        "ReadConsoleOutputCharacterW": (wintypes.BOOL, [handle, void, dword, Coord, word_ptr]),
        "WriteConsoleInputW": (wintypes.BOOL, [handle, ctypes.POINTER(InputRecord), dword, word_ptr]),
    }
    for name, (result, args) in api.items():
        function = getattr(kernel, name)
        function.argtypes = args
        function.restype = result

    def open_console(name, resources):
        value = kernel.CreateFileW(name, 0xC0000000, 3, None, 3, 0, None)
        if value == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        resources.callback(kernel.CloseHandle, value)
        return value

    def read_mode(console):
        mode = dword()
        if not kernel.GetConsoleMode(console, ctypes.byref(mode)):
            raise ctypes.WinError(ctypes.get_last_error())
        return mode.value

    def read_screen(console):
        info = ScreenInfo()
        if not kernel.GetConsoleScreenBufferInfo(console, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        rows = min(info.cursor.y + 1, 8)
        count = rows * info.size.x
        require(0 < count < 1 << 19, "unexpected private console size")
        data = ctypes.create_unicode_buffer(count)
        used = dword()
        start = Coord(0, info.cursor.y + 1 - rows)
        if not kernel.ReadConsoleOutputCharacterW(console, data, count, start, ctypes.byref(used)):
            raise ctypes.WinError(ctypes.get_last_error())
        return data[:used.value]

    echo_input = 0x4
    line_input = 0x2
    marker = "IAWINDOWSPROBETEXT123"
    with ExitStack() as resources:
        input_console = open_console("CONIN$", resources)
        output_console = open_console("CONOUT$", resources)
        initial_mode = read_mode(input_console) | echo_input | line_input
        if not kernel.SetConsoleMode(input_console, initial_mode):
            raise ctypes.WinError(ctypes.get_last_error())
        require(ctypes.sizeof(InputRecord) == 20, "unexpected console API input layout")
        proc = resources.enter_context(subprocess.Popen(
            [cli, "protect", "encrypt", fixture, "--output", output],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        resources.callback(stop, proc)
        for prompt in ("Passphrase:", "Repeat passphrase:"):
            deadline = time.monotonic() + 6
            seen = False
            while time.monotonic() < deadline and proc.poll() is None:
                seen |= prompt in read_screen(output_console)
                if seen and not (read_mode(input_console) & echo_input):
                    break
                time.sleep(0.015)
            else:
                if seen:
                    raise RuntimeError("echo mode remained enabled at observed password prompt")
                return {"status": "unavailable", "reason": "private console prompt not observed"}
            events = [InputRecord(1, KeyEvent(True, 1, 0xE7, 0, char, 0)) for char in marker]
            events.append(InputRecord(1, KeyEvent(True, 1, 0x0D, 0, "\r", 0)))
            records = (InputRecord * len(events))(*events)
            written = dword()
            if not kernel.WriteConsoleInputW(input_console, records, len(records), ctypes.byref(written)):
                raise ctypes.WinError(ctypes.get_last_error())
            require(written.value == len(records), "private console input was incomplete")
            require(marker not in read_screen(output_console), "synthetic marker echoed to private console")
        require(proc.wait(timeout=12) == 0, "interactive encryption command failed")
        require(read_mode(input_console) == initial_mode, "console mode was not restored")
        require(marker not in read_screen(output_console), "synthetic marker echoed to private console")
        run(cli, "protect", "verify", output, "--full", password=(marker + "\n").encode())
        return {"status": "passed", "method": "isolated Win32 console", "prompts": 2,
                "echo_disabled_at_each_prompt": True, "plaintext_marker_absent": True,
                "original_mode_restored": True, "encrypted_output_verified": True}


def console_worker(argv):
    try:
        result = console_test(*(Path(arg) for arg in argv))
    except OSError:
        result = {"status": "unavailable", "reason": "Win32 console APIs unavailable"}
    except RuntimeError as error:
        result = {"status": "failed", "reason": str(error)}
    except subprocess.SubprocessError:
        result = {"status": "failed", "reason": "interactive process exceeded deadline"}
    print(json.dumps(result), flush=True)
    return 0


def isolated_console(cli, fixture, work):
    start = subprocess.STARTUPINFO()
    start.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    start.wShowWindow = 0
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", Path(__file__).resolve(), "--echo-worker", cli,
             fixture, work / "interactive-protected.aiarc"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=40,
            creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=start)
        if result.returncode == 0:
            return json.loads(result.stdout)
        return {"status": "unavailable", "reason": "private console worker did not start"}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"status": "unavailable", "reason": "private console worker could not be observed"}


def record_stage(stages, label, action):
    try:
        result = action()
    except Win32Failure as error:
        stages[label] = {"status": "failed", "operation": error.operation, "win32_error": error.code}
    except RuntimeError as error:
        stages[label] = {"status": "failed", "reason": str(error)}
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        stages[label] = {"status": "failed", "reason": type(error).__name__}
        if isinstance(error, OSError) and getattr(error, "winerror", None) is not None:
            stages[label]["win32_error"] = error.winerror
    else:
        stages[label] = {"status": "passed"}
        return result
    return None


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "--echo-worker":
        return console_worker(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--work-parent", type=Path)
    args = parser.parse_args()
    cli = args.cli.resolve(strict=True)
    fixtures = args.fixtures.resolve(strict=True)
    require(os.name == "nt", "native Windows required")
    receipt = {"schema_version": 1, "job": "windows-protection-filesystem", "status": "failed",
               "terminal_echo": {"status": "not_run"}, "stages": {}}
    stages = receipt["stages"]
    try:
        require(not hasattr(ctypes.WinDLL("ntdll.dll"), "wine_get_version"), "Wine is not a native Windows run")
        with tempfile.TemporaryDirectory(dir=args.work_parent, prefix="aiarc-protection-ntfs-") as location:
            scratch = Path(location)
            private = scratch / "private"

            def initialize():
                ntfs = NativeNtfs()
                ntfs.check_volume(scratch)
                ntfs.create_private(private)
                return ntfs

            ntfs = record_stage(stages, "initialize_private_parent", initialize)
            work = scratch
            if ntfs is not None:
                receipt["private_ntfs_acls"] = private_acl(cli, fixtures, private, ntfs, stages)
                work = private
            else:
                # CPython 3.13 makes TemporaryDirectory private on Windows. Synthetic
                # staging and console checks can still run without an ACL inheritance claim.
                stages["test_private_output_acls"] = {"status": "not_run"}

            pair = record_stage(stages, "prepare_synthetic_envelope", lambda: synthetic_envelope(cli, work))
            if pair:
                plain, archive = pair
                receipt["authenticated_output_failure"] = record_stage(
                    stages, "test_authenticated_output_failure", lambda: authenticated_failure(cli, work, archive))
                receipt["output_contention"] = record_stage(
                    stages, "test_output_contention", lambda: output_race(cli, work, plain, archive))
            else:
                stages["test_authenticated_output_failure"] = {"status": "not_run"}
                stages["test_output_contention"] = {"status": "not_run"}
            receipt["terminal_echo"] = isolated_console(cli, fixtures / "basic-0.1.aiarc", work)
        failed = next((name for name, result in stages.items() if result["status"] != "passed"), None)
        if failed is None:
            receipt["status"] = "passed"
        else:
            receipt["failure"] = failed
    except RuntimeError as error:
        receipt["failure"] = str(error)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        receipt["failure"] = type(error).__name__
    args.report.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
