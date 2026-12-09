"""Package the frozen Windows candidate and Mac-authored synthetic NTFS fixture."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from windows_release_security_package import (
    FIXTURE_EVIDENCE_SHA, PYTHON_SHA, PYTHON_ZIP, ROOT, TARGET, embedded_python,
    macos_fixture, write_kit,
)
from check_return import read_regular


JOB = "windows-candidate-ntfs"
PROBE = "windows_candidate_ntfs_probe.py"
WINDOWS_CLI_SHA = "1f25be6db2eff490abed78aac70b95c26ad10f2098f255658f4a980ea3f483db"
FROZEN_MASTER_SHA = "60a94fed5a5382cd4ad0fd64615d7d271e1ac70b58dd28830491fb510afc1bf4"
FROZEN_BUILD_SHA = "7db0276e82610dd79d228bd7c0192e63ba043397288d79511e055b1109ea343d"
BUILD = "builds/windows-x86_64/build.json"
CLI = "builds/windows-x86_64/aiarc.exe"
SOURCE_MANIFEST = "manifests/source.sha256"
VENDOR_MANIFEST = "manifests/dependencies.sha256"
DECRYPT_REFERENCE = {
    "plaintext_sha256": "3d4774ed56b1be74d3844ecb4cb9ad4d9de7dd6060643b9468ac9e5833ed50e4",
    "plaintext_bytes": 1_241_627,
}


def frozen_candidate(freeze):
    master = read_regular(freeze / "SHA256SUMS", 128 << 10)
    if sha256(master).hexdigest() != FROZEN_MASTER_SHA:
        raise ValueError("frozen master checksum differs")
    entries = {name: fingerprint for fingerprint, name in
               (line.split("  ", 1) for line in master.decode("utf-8").splitlines())}
    if (entries[CLI], entries[BUILD]) != (WINDOWS_CLI_SHA, FROZEN_BUILD_SHA):
        raise ValueError("unexpected candidate entries in the frozen master checksum")

    raw_build = read_regular(freeze / BUILD, 128 << 10)
    if sha256(raw_build).hexdigest() != FROZEN_BUILD_SHA:
        raise ValueError("frozen candidate build record differs")
    build = json.loads(raw_build)
    if (build["format"], build["binary"], build["target"], build["binary_sha256"]) != (
        1, CLI, TARGET, WINDOWS_CLI_SHA
    ):
        raise ValueError("unexpected candidate identity in frozen build record")
    for name, key in ((SOURCE_MANIFEST, "source_manifest_sha256"),
                      (VENDOR_MANIFEST, "vendor_manifest_sha256")):
        actual = sha256(read_regular(freeze / name, 4 << 20)).hexdigest()
        if not actual == entries[name] == build[key]:
            raise ValueError(f"frozen manifest differs from the build record: {name}")
    if sha256(read_regular(freeze / "source/Cargo.lock", 1 << 20)).hexdigest() != build["cargo_lock_sha256"]:
        raise ValueError("frozen Cargo.lock differs from the build record")

    executable = read_regular(freeze / CLI, 16 << 20)
    if len(executable) != build["binary_size"] or sha256(executable).hexdigest() != WINDOWS_CLI_SHA:
        raise ValueError("frozen Windows candidate executable differs")
    return executable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target" / JOB)
    parser.add_argument("--freeze", type=Path, required=True, help="directory containing the original frozen build")
    parser.add_argument("--python-zip", type=Path,
                        default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    args = parser.parse_args()
    run = args.run.resolve()
    output = run / "windows-kit"
    for filename in (f"{JOB}-kit.zip", f"START-{JOB.upper()}.cmd"):
        path = output / filename
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"preserve the existing kit and choose another --run: {output}")

    support = Path(__file__).resolve().parent
    payload = macos_fixture()
    payload.update(embedded_python(args.python_zip))
    payload.update({name: read_regular(support / name, 128 << 10) for name in
                    (PROBE, "windows_release_security_probe.py", "windows_protection_fs.py")})
    payload["aiarc.exe"] = frozen_candidate(args.freeze)
    payload["phase3_probe.py"] = read_regular(ROOT / "tests/windows/phase3_probe.py", 128 << 10)
    manifest = {
        "schema_version": 1,
        "target": TARGET,
        "windows_cli_sha256": WINDOWS_CLI_SHA,
        "frozen_master_sha256": FROZEN_MASTER_SHA,
        "frozen_build_sha256": FROZEN_BUILD_SHA,
        "fixture_evidence_sha256": FIXTURE_EVIDENCE_SHA,
        "python_distribution_sha256": PYTHON_SHA,
        "decrypt_reference": DECRYPT_REFERENCE,
    }
    write_kit(run, payload, manifest, JOB, PROBE)


if __name__ == "__main__":
    main()
