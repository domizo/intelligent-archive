"""Assemble the offline Python SDK check for the native Windows x64 test PC."""
import argparse
from pathlib import Path

from phase3_package import FIXTURE_NAME, ROOT, add_runtime_options, digest, runtime_inputs, write_kit


PIP = "pip-26.2.2-py3-none-any.whl"
PIP_SHA256 = "6c69259890176edde144023eb8a77cca6ad103456655a43784092040cc4bc5cc"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target/phase4-python")
    parser.add_argument("--pip-wheel", type=Path, required=True, help="pip 26.2.2 from CPython ensurepip")
    parser.add_argument("--wheel", type=Path, required=True)
    add_runtime_options(parser)
    args = parser.parse_args()
    if args.pip_wheel.name != PIP or digest(args.pip_wheel) != PIP_SHA256:
        raise ValueError("unexpected pip bootstrap wheel")
    if not args.wheel.name.endswith("-cp310-abi3-win_amd64.whl"):
        raise ValueError("the wheel must target CPython 3.10 abi3 on Windows AMD64")
    payload, manifest = runtime_inputs(args)
    # Keep the embeddable distribution's isolated search path, adding only its own pip target.
    payload["python/python313._pth"] += b"\r\nLib/site-packages\r\n"
    payload.update({
        args.wheel.name: args.wheel.read_bytes(),
        PIP: args.pip_wheel.read_bytes(),
        "sdk_probe.py": (ROOT / "tests/windows/sdk_probe.py").read_bytes(),
        "phase3_probe.py": (ROOT / "tests/windows/phase3_probe.py").read_bytes(),
    })
    for name in ("tests/phase4/range.py", "tests/phase4/python_sdk.py", "fixtures/basic-0.1.aiarc",
                 "fixtures/preview-1.aiarc", "fixtures/intelligence-1.aiarc"):
        payload[name] = (ROOT / name).read_bytes()
    manifest.update(wheel=args.wheel.name, pip=PIP, archive=FIXTURE_NAME)
    write_kit(args.run.resolve(), payload, manifest, "sdk", "sdk_probe.py")


if __name__ == "__main__":
    main()
