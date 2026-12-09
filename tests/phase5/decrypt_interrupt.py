"""Measure interrupted decryption with a private, locally generated synthetic archive."""

import argparse
from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import shutil
import signal
import stat
import subprocess
import tempfile
import time


MIB = 1 << 20
SEED = 0xA1A2026
STAGE_PREFIX = ".aiarc-protection-"
PASSPHRASE = b"aiarc synthetic forced-stop verification only\n"
SENTINEL = b"unrelated synthetic file\n"
ATTEMPTS = 3
COMMAND_TIMEOUT = 150


def digest(path):
    with path.open("rb") as source:
        return digest_stream(source)


def digest_stream(source):
    result = sha256()
    for data in iter(lambda: source.read(MIB), b""):
        result.update(data)
    return result.hexdigest()


def run(cli, *args, secret=None, expected=0):
    result = subprocess.run([cli, *args], input=secret, capture_output=True,
                            timeout=COMMAND_TIMEOUT)
    if result.returncode != expected:
        raise RuntimeError(f"{args[:2]} exit {result.returncode}, expected {expected}: "
                           f"{result.stderr[:240]!r}")
    return result


def stage_paths(folder):
    return sorted(path for path in folder.iterdir() if path.name.startswith(STAGE_PREFIX))


def is_reparse(info):
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def regular_stage(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or is_reparse(info) or info.st_nlink != 1:
        raise RuntimeError("the observed staging path is not a single-link ordinary file")
    return info


def file_info(file, expected):
    observed = os.fstat(file.fileno())
    if not os.path.samestat(expected, observed):
        raise RuntimeError("staging file identity changed while opening it")
    return observed


def observe_prefix(path, prefix, complete_size):
    try:
        expected = regular_stage(path)
        with path.open("rb") as handle:
            # A descriptor query avoids cached directory-entry lengths on Windows.
            observed = file_info(handle, expected)
            if len(prefix) <= observed.st_size < complete_size and handle.read(len(prefix)) == prefix:
                return observed
    except FileNotFoundError:
        pass  # A stage may already have been published while this attempt was observed.
    except PermissionError as error:
        if getattr(error, "winerror", None) != 32:
            raise
    return None


def stop_posix(process):
    try:
        process.send_signal(signal.SIGSTOP)
    except ProcessLookupError:
        return False
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if process.returncode is not None:
            return False
        pid, status = os.waitpid(process.pid, os.WNOHANG | os.WUNTRACED)
        if pid and os.WIFSTOPPED(status):
            return True
        if pid:
            process.returncode = os.waitstatus_to_exitcode(status)
            return False
        time.sleep(0.001)
    raise RuntimeError("the test child did not reach a stopped state")


def interrupt(cli, sealed, final, prefix, complete_size):
    with subprocess.Popen([cli, "protect", "decrypt", sealed, "--output", final,
                           "--passphrase-stdin"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as child:
        try:
            child.stdin.write(PASSPHRASE)
            child.stdin.close()
            deadline = time.monotonic() + COMMAND_TIMEOUT
            while child.poll() is None:
                if time.monotonic() >= deadline:
                    raise RuntimeError("staged plaintext did not appear within the timeout")
                stages = stage_paths(final.parent)
                if len(stages) > 1:
                    raise RuntimeError("more than one staging candidate")
                if stages:
                    stage = stages[0]
                    observed = observe_prefix(stage, prefix, complete_size)
                    if observed is not None and not os.path.lexists(final):
                        if os.name != "nt" and not stop_posix(child):
                            break
                        child.kill()
                        code = child.wait(timeout=10)
                        expected_code = 1 if os.name == "nt" else -signal.SIGKILL
                        if code == expected_code:
                            return stage, observed, code
                        if code != 0:
                            raise RuntimeError(f"unexpected forced-stop exit code {code}")
                        break
                time.sleep(0.001)
            if child.returncode != 0:
                raise RuntimeError(f"test decrypt exited before the controlled stop: {child.returncode}")
            return None
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


def interrupted_residue(stage, observed, complete, size):
    residue = regular_stage(stage)
    if not os.path.samestat(observed, residue):
        raise RuntimeError("the leftover is not the staging file observed during decryption")
    result = sha256()
    with stage.open("rb") as recovered, complete.open("rb") as original:
        residue = file_info(recovered, residue)
        if not observed.st_size <= residue.st_size <= size:
            raise RuntimeError("the staging file shrank or exceeded the plaintext size")
        for stored in iter(lambda: recovered.read(MIB), b""):
            if stored != original.read(len(stored)):
                raise RuntimeError("the leftover is not a byte-for-byte plaintext prefix")
            result.update(stored)
    return residue, result.hexdigest()


def remove_exact_stage(stage, identity):
    current = regular_stage(stage)
    if not os.path.samestat(identity, current) or current.st_size != identity.st_size:
        raise RuntimeError("confirmed staging file changed before cleanup")
    stage.unlink()
    if os.path.lexists(stage):
        raise RuntimeError("confirmed staging file is still present")


def prepare(cli, workspace, mib):
    source = workspace / "source"
    source.mkdir(mode=0o777 if os.name == "nt" else 0o700)
    payload = source / "payload.bin"
    generator = random.Random(SEED)
    with payload.open("xb") as output:
        for _ in range(mib):
            output.write(generator.randbytes(MIB))
    raw_hash = digest(payload)
    basic = workspace / "source.aiarc"
    sealed = workspace / "sealed.aiarc"
    run(cli, "pack", source, "--compression", "fast", "--output", basic)
    if basic.stat().st_size < mib * MIB:
        raise RuntimeError("synthetic fixture did not produce a full-size archive")
    payload.unlink()
    source.rmdir()
    run(cli, "protect", "encrypt", basic, "--output", sealed, "--passphrase-stdin",
        secret=PASSPHRASE)
    return raw_hash, basic, sealed


def payload_digest(cli, archive):
    with tempfile.TemporaryFile(dir=archive.parent) as restored:
        result = subprocess.run([cli, "read", archive, "--path", "payload.bin"], stdout=restored,
                                stderr=subprocess.PIPE, timeout=COMMAND_TIMEOUT)
        if result.returncode:
            raise RuntimeError(f"original payload read failed with exit {result.returncode}")
        restored.seek(0)
        return digest_stream(restored)


def check_recovery(cli, workspace, basic, sealed, basic_hash, raw_hash, inspect_residue):
    size = basic.stat().st_size
    with basic.open("rb") as source:
        prefix = source.read(128)
    for attempt in range(1, ATTEMPTS + 1):
        output = workspace / f"output-{attempt}"
        # Python on Windows applies its own DACL for mode 0700. Use the checked parent's DACL.
        output.mkdir(mode=0o777 if os.name == "nt" else 0o700)
        if os.name != "nt" and stat.S_IMODE(output.stat().st_mode) != 0o700:
            raise RuntimeError("the output workspace is not private")
        final = output / "restored.aiarc"
        sentinel = output / "keep.txt"
        sentinel.write_bytes(SENTINEL)
        killed = interrupt(cli, sealed, final, prefix, size)
        if killed is None:
            if set(output.iterdir()) != {sentinel, final} or digest(final) != basic_hash:
                raise RuntimeError("completed stop attempt did not publish the expected archive")
            final.unlink()
            continue
        stage, observed, code = killed
        if os.path.lexists(final) or stage_paths(output) != [stage]:
            raise RuntimeError("forced stop left an unexpected output or staging inventory")
        residue, residue_hash = interrupted_residue(stage, observed, basic, size)
        if residue.st_size == size:
            remove_exact_stage(stage, residue)
            continue  # The stop bracketed publication, but missed partial writes.
        summary = {"method": "TerminateProcess" if os.name == "nt" else "SIGSTOP+SIGKILL",
                   "exit_code": code, "attempt": attempt,
                   "observed_plaintext_bytes": observed.st_size, "leftover_bytes": residue.st_size,
                   "stage_sha256": residue_hash, "matches_original_prefix": True,
                   "stage_mode": None if os.name == "nt" else f"{stat.S_IMODE(residue.st_mode):04o}",
                   "no_final_output": True}
        if inspect_residue is not None:
            summary["residue_acl"] = inspect_residue(stage)
        remove_exact_stage(stage, residue)
        if set(output.iterdir()) != {sentinel} or sentinel.read_bytes() != SENTINEL:
            raise RuntimeError("cleanup changed something other than the confirmed staging file")
        run(cli, "protect", "decrypt", sealed, "--output", final, "--passphrase-stdin",
            secret=PASSPHRASE)
        restored_hash = digest(final)
        status = json.loads(run(cli, "verify", final, "--full", "--json").stdout)
        restored_raw = payload_digest(cli, final)
        if restored_hash != basic_hash or restored_raw != raw_hash or status["verified"] != "full":
            raise RuntimeError("retry output did not match the original archive and payload")
        existing = run(cli, "protect", "decrypt", sealed, "--output", final, "--passphrase-stdin",
                       secret=PASSPHRASE, expected=7)
        if (set(output.iterdir()) != {sentinel, final} or sentinel.read_bytes() != SENTINEL
                or digest(final) != restored_hash):
            raise RuntimeError("repeat with an existing destination changed its bytes or left staging")
        return summary, {"same_destination": True, "full_verify": True,
                         "restored_archive_sha256": restored_hash, "original_file_sha256": restored_raw,
                         "existing_destination_exit_code": existing.returncode, "no_stage_files": True}
    raise RuntimeError("all bounded attempts missed partial staged decryption")


def evaluate(cli, work, *, mib=192, inspect_residue=None):
    """Run inside an already-private empty work directory; return a receipt without plaintext."""
    cli = Path(cli).resolve(strict=True)
    work = Path(work)
    parent = work.lstat()
    if not stat.S_ISDIR(parent.st_mode) or is_reparse(parent) or any(work.iterdir()):
        raise RuntimeError("an empty physical work directory is required")
    if os.name != "nt" and stat.S_IMODE(parent.st_mode) & 0o077:
        raise RuntimeError("the work directory must not permit group or other access")
    if not 16 <= mib <= 384:
        raise ValueError("test corpus must be 16–384 MiB")
    if shutil.disk_usage(work).free < (4 * mib + 64) * MIB:
        raise RuntimeError("insufficient free space for disposable decryption fixtures")
    private_workspace = (nullcontext(work) if os.name == "nt" else
                         tempfile.TemporaryDirectory(prefix="decrypt-interrupt-", dir=work))
    with private_workspace as name:
        workspace = Path(name).resolve(strict=True)
        raw_hash, basic, sealed = prepare(cli, workspace, mib)
        basic_hash, sealed_hash = digest(basic), digest(sealed)
        interruption, retry = check_recovery(cli, workspace, basic, sealed, basic_hash, raw_hash,
                                             inspect_residue)
        if digest(basic) != basic_hash or digest(sealed) != sealed_hash:
            raise RuntimeError("a test input changed during interruption or retry")
        return {"schema_version": 1, "status": "passed", "platform": platform.platform(),
                "cli_sha256": digest(cli),
                "synthetic": {"seed": SEED, "raw_bytes": mib * MIB, "raw_sha256": raw_hash},
                "archives": {"basic_bytes": basic.stat().st_size, "basic_sha256": basic_hash,
                             "encrypted_bytes": sealed.stat().st_size, "encrypted_sha256": sealed_hash,
                             "input_unchanged": True},
                "interruption": interruption,
                "cleanup": {"stage_removed": True, "unrelated_sentinel_unchanged": True}, "retry": retry}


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
    with tempfile.TemporaryDirectory(prefix="aiarc-decrypt-interrupt-", dir=options.work_parent) as work:
        result = evaluate(options.cli, Path(work).resolve(strict=True), mib=options.mib)
    data = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    with options.json.open("x", encoding="utf-8") as output:
        output.write(data)
    print(data, end="")


if __name__ == "__main__":
    main()
