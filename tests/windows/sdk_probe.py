"""Install the supplied SDK wheel and exercise it on the selected native Windows machine."""
import base64
from datetime import datetime, timezone
import hashlib
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import sysconfig
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parent


def install(manifest):
    wheel = ROOT / manifest["wheel"]
    pip = ROOT / manifest["pip"]
    target = Path(sysconfig.get_path("platlib")).resolve()
    if target != ROOT / "python/Lib/site-packages" or target.exists():
        raise RuntimeError("a fresh, kit-local Python installation is required")
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", "-c",
           "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module('pip', run_name='__main__')",
           str(pip), "--isolated", "--disable-pip-version-check", "install", "--no-index", "--no-deps",
           "--no-cache-dir", "--no-compile", "--only-binary=:all:", "--target", str(target), str(wheel)]
    subprocess.run(cmd, cwd=ROOT, env={**os.environ, "PIP_CONFIG_FILE": os.devnull}, timeout=90, check=True)
    importlib.invalidate_caches()
    installed = importlib.metadata.distribution("intelligent-archive")
    sdk = importlib.import_module("intelligent_archive")
    with zipfile.ZipFile(wheel) as original:
        member, = [n for n in original.namelist() if n.endswith(".pyd")]
        wheel_pyd = original.read(member)
        wheel_metadata, = [n for n in original.namelist() if n.endswith(".dist-info/WHEEL")]
        tag, = [line.removeprefix("Tag: ") for line in original.read(wheel_metadata).decode().splitlines()
                if line.startswith("Tag: ")]
    assert tag == "cp310-abi3-win_amd64"
    native = Path(sys.modules["intelligent_archive.intelligent_archive"].__file__).resolve()
    assert installed.read_text("INSTALLER").strip() == "pip"
    assert native == (target / member).resolve() and native.read_bytes() == wheel_pyd
    assert Path(sdk.__file__).resolve().is_relative_to(target)
    return {"installer": "pip", "pip_version": pip.name.split("-")[1], "no_index": True,
            "no_deps": True, "tag": tag, "native_member": member}, hashlib.sha256(wheel_pyd).hexdigest()


def exchange(archive, helpers, sdk):
    import intelligent_archive as ia

    fulltext = {}
    originals = {}
    with ia.open(archive) as reader:
        assert reader.verify(full=True) is None
        for lang, (query, _, path, expected, _) in helpers["CASES"].items():
            answer = reader.search(query, mode="fulltext", top_k=1)
            hit = helpers["check_search"](answer, lang, "fulltext")
            start, end = hit["locator"]["start"], hit["locator"]["end"]
            raw = reader.read_range(path, start, end - start)
            assert raw == expected and reader.read(path) == raw
            fulltext[lang] = answer
            originals[lang] = base64.b64encode(raw).decode("ascii")
        options = dict(mode="semantic", model="apple-word-en", top_k=1)
        sdk["rejects"](NotImplementedError, reader.search, "dog", **options)
        fallback = reader.search("dog", allow_fallback=True, **options)
        helpers["check_search"](fallback, "en", "semantic")
    return {"fulltext": fulltext, "originals": originals, "strict_error": "NotImplementedError",
            "fallback": fallback, "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}


def main():
    if not __debug__:
        raise RuntimeError("tests require Python assertions")
    manifest_bytes = (ROOT / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    for name, expected in manifest["files"].items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"unexpected kit input: {name}")
    helpers = runpy.run_path(str(ROOT / "phase3_probe.py"))
    archive = ROOT / manifest["archive"]
    environment = helpers["environment"](archive, False)
    assert environment["filesystem"] == "NTFS" and environment["drive_type"] == 3
    installation, native_digest = install(manifest)
    common = runpy.run_path(str(ROOT / "tests/phase4/python_sdk.py"))
    with tempfile.TemporaryDirectory(prefix="suite-", dir=ROOT) as work:
        sdk = common["check"](ROOT / "aiarc.exe", Path(work), model_fixture=archive)
    assert sdk["installed_extension_sha256"] == native_digest
    receipt = {
        "schema_version": 1, "job": "phase4-python-windows", "status": "passed",
        "environment": environment, "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "wheel_sha256": manifest["files"][manifest["wheel"]], "installed_extension_sha256": native_digest,
        "install": installation, "sdk": sdk, "mac_exchange": exchange(archive, helpers, common),
        "finished_utc": datetime.now(timezone.utc).isoformat(),
    }
    with (ROOT / "results/receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    print("PASS phase4-python-windows (native x64 Windows)")


if __name__ == "__main__":
    main()
