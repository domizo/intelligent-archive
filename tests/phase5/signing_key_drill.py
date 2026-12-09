"""Exercise sender and recipient procedures with disposable signing keys."""

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import platform
import secrets
from shutil import copyfile
import stat
import tempfile

from decrypt_interrupt import digest, run


@dataclass(frozen=True)
class Approval:
    revision: int
    key_sha256: str
    archive_sha256: str


def secret():
    return secrets.token_hex(32).encode("ascii") + b"\n"


def signature(cli, command, *args, password, expected=0):
    return run(cli, "signature", command, *args, "--passphrase-stdin",
               secret=password, expected=expected)


def verify(cli, archive, key, signed, expected=0):
    result = run(cli, "signature", "verify", archive, "--public-key", key,
                 "--signature", signed, "--json", expected=expected)
    if expected == 0 and json.loads(result.stdout)["signature_verified"] is not True:
        raise AssertionError("CLI did not confirm the signature")
    if expected != 0 and result.stdout:
        raise AssertionError("signature rejection unexpectedly emitted a result")
    return result.returncode


def approval(revision, key, archive):
    return Approval(revision, digest(key), digest(archive))


def receive(cli, current, revision, key, archive, signed):
    # The recipient has already obtained current from its approval channel, apart
    # from the delivery. It never advances the approved revision from delivery files.
    if revision != current.revision:
        return "revision_rejected"
    if key.stat().st_size != 32 or digest(key) != current.key_sha256:
        return "fingerprint_rejected"
    if digest(archive) != current.archive_sha256:
        return "archive_hash_rejected"
    verify(cli, archive, key, signed)
    return "accepted"


def deliver(files, destination):
    destination.mkdir(mode=0o700)
    return tuple(Path(copyfile(source, destination / source.name)) for source in files)


def write_private(path, encrypted):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(encrypted)


def build_release(cli, folder, name, signing_key, key_secret):
    folder.mkdir(mode=0o700)
    source = folder / "source"
    source.mkdir(mode=0o700)
    (source / "release.txt").write_text(f"Synthetic signing drill: {name}\n", encoding="utf-8")
    basic = folder / "basic.aiarc"
    sealed = folder / f"{name}.aiarc"
    signed = folder / f"{name}.sig"
    public = folder / f"{name}.pub"
    archive_secret = secret()
    run(cli, "pack", source, "--output", basic)
    run(cli, "protect", "encrypt", basic, "--output", sealed, "--passphrase-stdin",
        secret=archive_secret)
    run(cli, "protect", "verify", sealed, "--full", "--passphrase-stdin", secret=archive_secret)
    signature(cli, "public-key", signing_key, "--output", public, password=key_secret)
    signature(cli, "sign", sealed, "--key", signing_key, "--output", signed, password=key_secret)
    return public, sealed, signed


def evaluate(cli, work):
    issuer, backups, recovery, receiver = tuple(work / name for name in
                                               ("issuer", "backups", "recovery", "recipient"))
    for folder in issuer, backups, recovery, receiver:
        folder.mkdir(mode=0o700)

    first_password, second_password = secret(), secret()
    first_key, second_key = issuer / "old.aiarc-key", issuer / "current.aiarc-key"
    signature(cli, "keygen", "--output", first_key, password=first_password)
    first = build_release(cli, issuer / "first", "edition-1", first_key, first_password)
    first_pin = approval(1, *first[:2])
    first_delivery = deliver(first, receiver / "old")
    assert receive(cli, first_pin, 1, *first_delivery) == "accepted"

    backup = backups / "old.aiarc-key"
    saved_digest = digest(first_key)
    write_private(backup, first_key.read_bytes())
    assert digest(backup) == saved_digest
    first_key.unlink()  # Simulated loss of a freshly generated synthetic key.
    assert not first_key.exists()
    restored = recovery / "old.aiarc-key"
    write_private(restored, backup.read_bytes())
    assert digest(restored) == saved_digest
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in (backup, restored))
    restored_public, restored_signature = recovery / "restored.pub", recovery / "restored.sig"
    signature(cli, "public-key", restored, "--output", restored_public, password=first_password)
    signature(cli, "sign", first[1], "--key", restored, "--output", restored_signature,
              password=first_password)
    assert digest(restored_public) == first_pin.key_sha256
    assert restored_signature.read_bytes() == first[2].read_bytes()
    assert receive(cli, first_pin, 1, restored_public, first_delivery[1], restored_signature) == "accepted"

    invalid_output = recovery / "must-not-exist.pub"
    signature(cli, "public-key", restored, "--output", invalid_output, password=secret(), expected=3)
    assert not invalid_output.exists()
    damaged = recovery / "short.aiarc-key"
    write_private(damaged, backup.read_bytes()[:-1])
    signature(cli, "public-key", damaged, "--output", invalid_output, password=first_password,
              expected=3)
    assert not invalid_output.exists() and digest(backup) == saved_digest

    signature(cli, "keygen", "--output", second_key, password=second_password)
    second = build_release(cli, issuer / "current", "edition-2", second_key, second_password)
    second_pin = approval(2, *second[:2])
    second_delivery = deliver(second, receiver / "current")
    assert first_pin.key_sha256 != second_pin.key_sha256
    assert first_pin.archive_sha256 != second_pin.archive_sha256
    assert receive(cli, first_pin, 1, *second_delivery) == "fingerprint_rejected"
    assert receive(cli, second_pin, 2, *second_delivery) == "accepted"
    assert receive(cli, second_pin, 1, *first_delivery) == "revision_rejected"

    # Isolate the retired-key and old-edition checks on otherwise valid test pairs.
    retired_signature = recovery / "current-with-retired-key.sig"
    signature(cli, "sign", second[1], "--key", restored, "--output", retired_signature,
              password=first_password)
    assert verify(cli, second_delivery[1], first_delivery[0], retired_signature) == 0
    assert receive(cli, second_pin, 2, first_delivery[0], second_delivery[1],
                   retired_signature) == "fingerprint_rejected"
    assert verify(cli, second_delivery[1], second_delivery[0], retired_signature, expected=3) == 3

    previous_signature = issuer / "old-with-current-key.sig"
    signature(cli, "sign", first[1], "--key", second_key, "--output", previous_signature,
              password=second_password)
    assert verify(cli, first_delivery[1], second_delivery[0], previous_signature) == 0
    assert receive(cli, second_pin, 2, second_delivery[0], first_delivery[1],
                   previous_signature) == "archive_hash_rejected"
    assert receive(cli, second_pin, 2, *second_delivery) == "accepted"

    return {
        "schema_version": 1, "status": "passed", "platform": platform.platform(),
        "cli_sha256": digest(cli), "disposable_keys": True, "approvals": [asdict(first_pin), asdict(second_pin)],
        "checks": {
            "baseline_recipient_acceptance": True,
            "backup_restored_with_same_public_key_and_signature": True,
            "wrong_passphrase_rejected_without_output": True,
            "truncated_backup_rejected_without_output": True,
            "next_key_rejected_before_approval": True,
            "approved_current_release_accepted": True,
            "retired_key_for_current_archive_rejected": True,
            "retired_signature_with_current_pin_exit_3": True,
            "previous_revision_rejected": True,
            "old_archive_signed_by_current_key_rejected": True,
        },
    }


def main():
    if not __debug__:
        raise RuntimeError("the drill requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--json", type=Path, required=True)
    options = parser.parse_args()
    if options.json.exists() or options.json.is_symlink():
        parser.error("choose a new receipt path")
    with tempfile.TemporaryDirectory(prefix="aiarc-signing-drill-") as work:
        result = evaluate(options.cli.resolve(strict=True), Path(work).resolve(strict=True))
    receipt = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    with options.json.open("x", encoding="utf-8") as output:
        output.write(receipt)
    print(receipt, end="")


if __name__ == "__main__":
    main()
