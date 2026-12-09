"""Package the application's signed MCP helper as a local Claude Desktop extension."""

import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import zipfile


NOTICE_NAMES = ("THIRD-PARTY-NOTICES.txt", "RUST-STANDARD-LIBRARY.html", "inventory.json")
PRODUCT_LICENSE = Path(__file__).resolve().parents[1] / "LICENSE"


def add_file(bundle, source, name, permissions):
    info = zipfile.ZipInfo(name)
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | permissions) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    with source.open("rb") as input_file, bundle.open(info, "w") as output_file:
        shutil.copyfileobj(input_file, output_file)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="Staged app with a signed, MCP-enabled aiarc helper")
    parser.add_argument("--notices", type=Path, help="Include the product LICENSE and staged notices for the MCP CLI")
    args = parser.parse_args()
    contents = args.app / "Contents"
    worker = contents / "XPCServices/LocalAI.xpc"
    helper = worker / "Contents/Helpers/aiarc"
    if not stat.S_ISREG(helper.lstat().st_mode) or not os.access(helper, os.X_OK):
        parser.error("expected an executable aiarc helper in the staged app")
    release_files = {}
    if args.notices is not None:
        release_files = {"LICENSE": PRODUCT_LICENSE}
        release_files.update({f"licenses/{name}": args.notices / name for name in NOTICE_NAMES})
        for member, source in release_files.items():
            if source.is_symlink() or not source.is_file() or not source.stat().st_size:
                parser.error(f"missing a regular, nonempty release license or notice file: {member}")
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", worker, helper], check=True)

    # Use the signed manifest that the app uses for version checks.
    manifest = worker / "Contents/Resources/LocalAI/ClaudeExtension.json"
    output = contents / "Resources/Intelligent Archive for Claude.mcpb"
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".claude-") as tmp:
        packaged = Path(tmp) / "extension.mcpb"
        with zipfile.ZipFile(packaged, "w") as bundle:
            add_file(bundle, manifest, "manifest.json", 0o644)
            add_file(bundle, helper, "server/aiarc", 0o755)
            for member, source in release_files.items():
                add_file(bundle, source, member, 0o644)
        os.link(packaged, output)


if __name__ == "__main__":
    main()
