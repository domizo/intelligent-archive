"""Package the reviewed CLI and the offline native Windows interruption probe."""

import argparse
from pathlib import Path

from windows_release_security_package import (
    PYTHON_SHA, PYTHON_ZIP, REVIEW_SHA, ROOT, TARGET, WINDOWS_CLI_SHA, embedded_python,
    reviewed_cli, write_kit,
)


JOB = "windows-decrypt-interrupt-native"
PROBE = "windows_decrypt_interrupt_probe.py"
HARNESS = "decrypt_interrupt.py"
ACL_HELPER = "windows_protection_fs.py"
ENVIRONMENT_PROBE = "phase3_probe.py"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target/phase5-decrypt-interrupt")
    parser.add_argument("--exe", type=Path,
                        default=ROOT / "target/release-security-review/windows-cli/aiarc.exe")
    parser.add_argument("--python-zip", type=Path,
                        default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    args = parser.parse_args()
    run = args.run.resolve()
    output = run / "windows-kit"
    for filename in (f"{JOB}-kit.zip", f"START-{JOB.upper()}.cmd"):
        if (output / filename).exists():
            raise FileExistsError(f"preserve the existing kit and choose another --run: {output}")

    support = Path(__file__).resolve().parent
    payload = embedded_python(args.python_zip)
    payload.update({name: (support / name).read_bytes() for name in (PROBE, HARNESS, ACL_HELPER)})
    payload["aiarc.exe"] = reviewed_cli(args.exe)
    payload[ENVIRONMENT_PROBE] = (ROOT / "tests/windows" / ENVIRONMENT_PROBE).read_bytes()
    manifest = {"schema_version": 1, "target": TARGET,
                "windows_cli_sha256": WINDOWS_CLI_SHA, "review_evidence_sha256": REVIEW_SHA,
                "python_distribution_sha256": PYTHON_SHA}
    write_kit(run, payload, manifest, JOB, PROBE)


if __name__ == "__main__":
    main()
