"""Exercise POSIX process and kernel failures against the real release CLI."""
import os
from pathlib import Path
import random
import resource
import signal
import subprocess
import sys
import tempfile
import time


def restrict_file_size():
    # Only the dedicated child process inherits the limit and signal handler.
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024, 1024))


def observe_first_chunk(process, directory):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and process.poll() is None:
        if any(file.stat().st_size > 64 for file in directory.glob(".aiarc-pack-*")):
            return
        time.sleep(0.001)
    raise AssertionError("the child did not reach its first stored chunk")


def run(cli, root):
    source = root / "source"
    source.mkdir()
    data = source / "data"
    random_bytes = random.Random(174)
    with data.open("wb") as stream:
        for _ in range(64):
            stream.write(random_bytes.randbytes(1024 * 1024))
    for mode in ["file-size-limit", "modify-open-file", "interrupt"]:
        directory = root / mode
        directory.mkdir()
        output = directory / "out.aiarc"
        sentinel = directory / "existing"
        sentinel.write_bytes(b"keep")
        command = [cli, "pack", source, "--output", output, "--compression", "high"]
        kwargs = {"preexec_fn": restrict_file_size} if mode == "file-size-limit" else {}
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs) as child:
            try:
                if mode != "file-size-limit":
                    observe_first_chunk(child, directory)
                if mode == "modify-open-file":
                    old = data.stat()
                    os.utime(data, ns=(old.st_atime_ns, old.st_mtime_ns - 900_000_000_000))
                if mode == "interrupt":
                    child.terminate()
                _, stderr = child.communicate(timeout=90)
                expected = {"file-size-limit": 5, "modify-open-file": 7, "interrupt": -signal.SIGTERM}[mode]
                assert child.returncode == expected, (mode, child.returncode, stderr)
            finally:
                if child.poll() is None:
                    child.kill()
            assert not output.exists() and sentinel.read_bytes() == b"keep"
            if mode != "interrupt":
                assert not list(directory.glob(".aiarc-pack-*"))
            print(f"{mode}: child {child.returncode}, no published output, sentinel intact")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="aiarc-fault-") as temp:
        run(Path(sys.argv[1]).resolve(strict=True), Path(temp).resolve())
