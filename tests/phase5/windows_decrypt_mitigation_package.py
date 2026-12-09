"""Package the Windows mitigation candidate with the offline native NTFS probe."""

import argparse
from hashlib import sha256
from pathlib import Path

from windows_release_security_package import (
    PYTHON_SHA, PYTHON_ZIP, ROOT, TARGET, embedded_python, write_kit,
)
from check_return import read_regular


JOB = "windows-decrypt-mitigation-native"
PROBE = "windows_decrypt_mitigation_probe.py"
INPUTS = {
    PROBE: ROOT / "tests/phase5" / PROBE,
    "decrypt_mitigation.py": ROOT / "tests/phase5/decrypt_mitigation.py",
    "decrypt_interrupt.py": ROOT / "tests/phase5/decrypt_interrupt.py",
    "windows_protection_fs.py": ROOT / "tests/phase5/windows_protection_fs.py",
    "phase3_probe.py": ROOT / "tests/windows/phase3_probe.py",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target/phase5-decrypt-mitigation")
    parser.add_argument("--exe", type=Path, required=True, help="the new Windows mitigation candidate")
    parser.add_argument("--exe-sha256", required=True, help="candidate SHA-256 from the build record")
    parser.add_argument("--python-zip", type=Path,
                        default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    args = parser.parse_args()
    run = args.run.resolve()
    output = run / "windows-kit"
    for filename in (f"{JOB}-kit.zip", f"START-{JOB.upper()}.cmd"):
        path = output / filename
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"preserve existing evidence and choose another --run: {output}")

    executable = read_regular(args.exe, 16 << 20)
    fingerprint = sha256(executable).hexdigest()
    if fingerprint != args.exe_sha256.lower():
        raise ValueError("Windows CLI SHA-256 differs from the provided build record")
    payload = embedded_python(args.python_zip)
    payload.update({name: read_regular(path, 128 << 10) for name, path in INPUTS.items()})
    payload["aiarc.exe"] = executable
    manifest = {"schema_version": 1, "job": JOB, "target": TARGET,
                "windows_cli_sha256": fingerprint, "python_distribution_sha256": PYTHON_SHA}
    write_kit(run, payload, manifest, JOB, PROBE)


if __name__ == "__main__":
    main()
