"""Assemble the local Windows viewer validation kit from fixed Mac test inputs."""
import argparse
from pathlib import Path

from phase3_package import ROOT, PYTHON_ZIP, PYTHON_SHA, embedded_python, write_kit
from package_r06 import digest


RUN = ROOT / "target/phase4-windows"
SAMPLES = {
    "01-Preview.aiarc": "3ad76fc0c90b5c1dc024989af13a3450c7946e44ffa02e6889e0a2f8f7d40d0d",
    "03-Text.aiarc": "52f49caf9808dddb0743f09dbd7b4689ba1d18e65f97708af7b23608ba391612",
    "06-Damaged.aiarc": "22e0687e3a4f5167a3f7fef35f0c3ae19290ac6cece257592c6ca309a7c60c59",
    "04-Empty.aiarc": "9712b24e14edaa7ee0d92353d20c5ecfa29d1c393c013790669486f0dbbe57e0",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=RUN)
    parser.add_argument("--samples", type=Path, default=ROOT / "target/phase2/finder-samples")
    parser.add_argument("--python-zip", type=Path, default=ROOT / ".local-ia/r06/toolchain/downloads" / PYTHON_ZIP)
    args = parser.parse_args()
    files = embedded_python(args.python_zip)
    for name, expected in SAMPLES.items():
        path = args.samples / name
        if digest(path) != expected:
            raise ValueError("Unexpected Mac sample: " + name)
        files[name] = path.read_bytes()
    files["basic-0.1.aiarc"] = (ROOT / "fixtures/basic-0.1.aiarc").read_bytes()
    files["invalid.aiarc"] = b"Intelligent Archive invalid header fixture\n"
    files["aiarc_ffi.dll"] = (args.run / "dist/aiarc_ffi.dll").read_bytes()
    for name in ("ArchiveReader.cs", "Viewer.cs", "build-viewer.cmd"):
        files[name] = (ROOT / "apps/windows" / name).read_bytes()
    for name in ("viewer_probe.py", "phase3_probe.py", "ViewerChecks.cs"):
        files[name] = Path(__file__).with_name(name).read_bytes()
    manifest = {"schema_version": 1, "job": "phase4-windows-viewer",
                "python_sha256": PYTHON_SHA, "mac_samples": SAMPLES}
    write_kit(args.run.resolve(), files, manifest, "viewer", "viewer_probe.py")


if __name__ == "__main__":
    main()
