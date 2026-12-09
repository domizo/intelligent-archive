"""Interrupt a real sidecar write on Unix using a file-size limit on the child only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def limit_output():
    signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))


def check(binary, directory):
    archive = directory / "original.aiarc"
    archive.write_bytes((ROOT / "fixtures/basic-0.1.aiarc").read_bytes())
    original = hashlib.sha256(archive.read_bytes()).hexdigest()
    index = directory / "private.iaidx"
    command = [binary, "index", archive, "--all", "--index-path", index, "--json"]
    attempt = subprocess.run(command, preexec_fn=limit_output, capture_output=True)
    assert attempt.returncode == -signal.SIGXFSZ, (attempt.returncode, attempt.stderr)
    assert set(directory.iterdir()) == {archive}
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == original
    subprocess.run(command, check=True, capture_output=True)
    saved = index.read_bytes()
    assert len(saved) > 4096
    assert subprocess.run(command, capture_output=True).returncode != 0
    assert index.read_bytes() == saved
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == original
    assert set(directory.iterdir()) == {archive, index}
    return {"platform": os.uname().sysname, "signal": "SIGXFSZ", "child_file_limit_bytes": 4096,
            "partial_entries": 0, "archive_sha256": original, "retry_sidecar_bytes": len(saved),
            "existing_index_unchanged": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="aiarc-index-interrupt-") as work:
        print(json.dumps(check(args.binary.resolve(strict=True), Path(work).resolve())))
