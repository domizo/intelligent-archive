"""Validate a built Claude extension and exercise its exact signed MCP executable."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "crates/aiarc-mcp/tests"))
from stdio import TOOLS, client


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(app, fixture, work, notices):
    contents = app / "Contents"
    bundle_path = contents / "Resources/Intelligent Archive for Claude.mcpb"
    worker = contents / "XPCServices/LocalAI.xpc"
    helper = worker / "Contents/Helpers/aiarc"
    release_manifest = worker / "Contents/Resources/LocalAI/ClaudeExtension.json"
    binary = work / "server/aiarc"
    binary.parent.mkdir()

    with zipfile.ZipFile(bundle_path) as bundle:
        expected = {"manifest.json", "server/aiarc"}
        if notices is not None:
            release_files = {"LICENSE": ROOT / "LICENSE"}
            for name in ("THIRD-PARTY-NOTICES.txt", "RUST-STANDARD-LIBRARY.html", "inventory.json"):
                release_files[f"licenses/{name}"] = notices / name
            for path, source in release_files.items():
                expected.add(path)
                assert bundle.read(path) == source.read_bytes()
                info = bundle.getinfo(path)
                assert stat.S_ISREG(info.external_attr >> 16)
                assert stat.S_IMODE(info.external_attr >> 16) == 0o644
        assert sorted(bundle.namelist()) == sorted(expected)
        manifest_bytes = bundle.read("manifest.json")
        assert manifest_bytes == release_manifest.read_bytes()
        manifest = json.loads(manifest_bytes)
        info = bundle.getinfo("server/aiarc")
        assert stat.S_ISREG(info.external_attr >> 16)
        assert stat.S_IMODE(info.external_attr >> 16) == 0o755
        with bundle.open(info) as member, binary.open("xb") as output:
            shutil.copyfileobj(member, output)
        binary.chmod(stat.S_IMODE(info.external_attr >> 16))

    assert manifest["manifest_version"] == "0.3"
    assert manifest["server"]["type"] == "binary"
    assert manifest["server"]["entry_point"] == "server/aiarc"
    assert manifest["compatibility"]["platforms"] == ["darwin"]
    assert manifest["name"] == "intelligent-archive"
    assert tuple(manifest["user_config"]) == ("archive_path",)
    field = manifest["user_config"]["archive_path"]
    assert field["type"] == "file" and field["required"] and not field["multiple"]
    assert "default" not in field
    sample = work / "Basic sample 日本語.aiarc"
    shutil.copyfile(fixture, sample)
    archive_sha256 = checksum(fixture)
    config = manifest["server"]["mcp_config"]
    assert config["command"].replace("${__dirname}", str(work)) == str(binary)
    argv = [str(sample) if value == "${user_config.archive_path}" else value for value in config["args"]]
    assert argv == ["mcp", "serve", "--allow-archive", str(sample)]
    assert checksum(binary) == checksum(helper)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", binary], check=True)
    arch = subprocess.check_output(["/usr/bin/lipo", "-archs", binary], text=True).strip()
    assert arch == "arm64"

    confinement = ["/usr/bin/sandbox-exec", "-p", "(version 1) (allow default) (deny network*) (deny file-write*)"]
    with client(binary, [sample], command_prefix=confinement) as rpc:
        tools = rpc.request("tools/list", {})["result"]["tools"]
        assert {tool["name"] for tool in tools} == TOOLS
        assert all(tool["annotations"]["readOnlyHint"] for tool in tools)
        allowed, = rpc.call("list_archives", {})["archives"]
        assert allowed["display_name"] == sample.name
        target = {"archive_id": allowed["archive_id"]}
        result = rpc.call("search", dict(target, query="hello", mode="literal", allow_scan=True,
                                         filters={"prefix": "docs/"}))
        hit, = result["results"]
        assert (hit["path"], hit["locator"]["start"], hit["locator"]["end"]) == ("docs/a.txt", 0, 5)
        target["file_id"] = hit["file_id"]
        original = rpc.call("read_range", dict(target, offset=0, length=6))
        raw = base64.b64decode(original["data"], validate=True)
        assert (original["path"], original["locator"]["start"], original["locator"]["end"]) == ("docs/a.txt", 0, 6)
        assert raw == b"hello\n" and original["source_digest"] == hit["source_digest"]
    assert checksum(sample) == archive_sha256 == checksum(fixture)
    assert sorted(p.name for p in work.iterdir()) == [sample.name, "server"]
    return {
        "bundle_sha256": checksum(bundle_path),
        **({"product_license_sha256": checksum(ROOT / "LICENSE")} if notices is not None else {}),
        "extension_version": manifest["version"],
        "helper_sha256": checksum(binary),
        "archive_sha256": archive_sha256,
        "architecture": arch,
        "tools": len(tools),
        "authorized_archives": 1,
        "path": original["path"],
        "literal_match": [0, 5],
        "original_range": [0, 6],
        "original_hex": raw.hex(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--fixture", type=Path, default=ROOT / "fixtures/basic-0.1.aiarc")
    parser.add_argument("--notices", type=Path, help="Confirm the extension carries the product LICENSE and these notices")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="ia-claude-check-", dir="/private/tmp") as tmp:
        print(json.dumps(verify(args.app.resolve(strict=True), args.fixture.resolve(strict=True),
                                Path(tmp), args.notices), indent=2))


if __name__ == "__main__":
    main()
