"""Build the offline NTFS kit from the reviewed CLI and recorded Mac fixture."""

import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/windows"))
from phase3_package import PYTHON_SHA, PYTHON_ZIP, embedded_python, write_kit  # noqa: E402

JOB = "windows-release-security-native"
PROBE = "windows_release_security_probe.py"
TARGET = "x86_64-pc-windows-gnullvm"
WINDOWS_CLI_SHA = "cb675d6dbdd45d48800d1ed8db819c89adc556c75f2bf83bc2164f6a4ad26056"
REVIEW_EVIDENCE = ROOT / "docs/internal/evidence/release-security-review-2026-12-09.zip"
REVIEW_SHA = "06fa3d7dcb57b41e76def0e13bd0e0169d998f53310843a75d474f4f95728ff0"
FIXTURE_EVIDENCE = ROOT / "docs/internal/evidence/phase5-protected-search-native-2026-12-09.zip"
FIXTURE_EVIDENCE_SHA = "0905fb1eed6f7c9c6a3253e0be47bcc38d8f3db535d9e36871b0b5fa9e72d5a0"
FIXTURE_HASHES = {
    "macos.sealed.aiarc": "39d895a8fef9360f7c9661738fb60d21efeb20addcaf6316f5f6257992a8c8f8",
    "macos-reference.json": "deb5ab329180759996c309a995cc6111c0e53e2c88feeb8a2230af305890ac0f",
}


def checked_archive(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"unexpected evidence archive hash: {path.name}")
    return zipfile.ZipFile(io.BytesIO(raw))


def reviewed_cli(path):
    with checked_archive(REVIEW_EVIDENCE, REVIEW_SHA) as evidence:
        reviewed = json.loads(evidence.read("review.json"))["windows"]
    if (reviewed["target"], reviewed["build_exit_code"], reviewed["binary_sha256"]) != (
        TARGET, 0, WINDOWS_CLI_SHA
    ):
        raise ValueError("unexpected Windows build in the security review")
    executable = path.read_bytes()
    if sha256(executable).hexdigest() != WINDOWS_CLI_SHA:
        raise ValueError("the Windows executable does not match the reviewed build")
    return executable


def macos_fixture():
    with checked_archive(FIXTURE_EVIDENCE, FIXTURE_EVIDENCE_SHA) as evidence:
        payload = {name: evidence.read(f"inputs/{name}") for name in FIXTURE_HASHES}
    for name, data in payload.items():
        if sha256(data).hexdigest() != FIXTURE_HASHES[name]:
            raise ValueError(f"unexpected Mac fixture hash: {name}")
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target" / JOB)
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
    payload = macos_fixture()
    payload.update({
        "aiarc.exe": reviewed_cli(args.exe),
        PROBE: Path(__file__).with_name(PROBE).read_bytes(),
        "phase3_probe.py": (ROOT / "tests/windows/phase3_probe.py").read_bytes(),
    })
    payload.update(embedded_python(args.python_zip))
    manifest = {
        "schema_version": 1,
        "target": TARGET,
        "windows_cli_sha256": WINDOWS_CLI_SHA,
        "review_evidence_sha256": REVIEW_SHA,
        "fixture_evidence_sha256": FIXTURE_EVIDENCE_SHA,
        "python_distribution_sha256": PYTHON_SHA,
    }
    write_kit(run, payload, manifest, JOB, PROBE)


if __name__ == "__main__":
    main()
