"""Verify the Windows viewer's real desktop results, returned executable and PNG captures."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import struct
import tempfile
import zipfile

from phase3_package import PYTHON_SHA, ROOT
from viewer_package import RUN, SAMPLES
from check_return import read_regular, read_return_files
from phase3_probe import matches_windows_test_address
from check_phase3 import require


CHECKS = [
    "startup path and Japanese text preview", "Open dialog switches archive", "embedded landscape rendered",
    "row selection switches image to text",
    "100 and 28 rows, forward and back", "path filter resets pagination", "Basic listing and missing preview",
    "damaged preview refused while listing remains available", "empty archive", "invalid archive rejected",
]
LIMITS = {"receipt.json": 65536, "run.log": 65536, "IntelligentArchive.exe": 1 << 20,
          "text.png": 2 << 20, "image.png": 2 << 20}


def verify(path, manifest_bytes, launcher, kit_sum):
    with zipfile.ZipFile(io.BytesIO(read_regular(path, 8 << 20))) as archive:
        names = [i.orig_filename.replace("\\", "/") for i in archive.infolist()]
        require(sorted(n for n in names if n != "results/") == sorted("results/" + n for n in LIMITS),
                "unexpected returned archive inventory")
    files = read_return_files(path, LIMITS)
    kit_hash, kit_name = kit_sum.decode().strip().split()
    require(kit_name == "windows-kit/viewer-kit.zip" and len(kit_hash) == 64 and launcher.count(kit_hash.encode()) == 1,
            "wrong launcher kit fingerprint")
    manifest = json.loads(manifest_bytes)
    receipt = json.loads(files["receipt.json"].decode("utf-8-sig"))
    host = receipt["environment"]
    require(manifest["job"] == receipt["job"] == "phase4-windows-viewer"
            and manifest["schema_version"] == receipt["schema_version"] == 1 and receipt["status"] == "passed"
            and datetime.fromisoformat(receipt["finished_utc"]).tzinfo == timezone.utc
            and manifest["python_sha256"] == PYTHON_SHA and manifest["mac_samples"] == SAMPLES
            and all(manifest["files"][k] == v for k, v in SAMPLES.items())
            and receipt["manifest_sha256"] == sha256(manifest_bytes).hexdigest()
            and receipt["native_sha256"] == manifest["files"]["aiarc_ffi.dll"], "input or receipt mismatch")
    require(host["system"] == "Windows" and host["bits"] == 64 and host["machine"].upper() == "AMD64"
            and host["filesystem"] == "NTFS" and host["drive_type"] == 3 and host["wine"] is False
            and host["native_machine"] == "0x8664" and host["process_machine"] == "0x0000"
            and matches_windows_test_address(host),
            "unexpected validation host")
    log = files["run.log"].decode("utf-8-sig").splitlines()
    ui = receipt["ui"]
    require(ui["passed"] == CHECKS and log[:1] == ["Probe exit code: 0"] and "PASS native Windows archive viewer" in log
            and all("PASS " + check in log for check in CHECKS), "incomplete UI run")
    require(ui["seen"]["excerpt"].splitlines() == ["スケッチノート", "テキスト抜粋と部分展開の動作確認用に作成した文章です。"]
            and ui["seen"]["error"].startswith("開けませんでした"), "unexpected viewer content")
    expected = {n: sha256(files[n]).hexdigest() for n in ("IntelligentArchive.exe", "text.png", "image.png")}
    require(expected == receipt["outputs"], "an output differs from its recorded SHA-256")
    for n in ("text.png", "image.png"):
        png = files[n]
        require(png[:8] == b"\x89PNG\r\n\x1a\n" and png[12:16] == b"IHDR", "invalid screenshot")
        w, h = struct.unpack_from(">II", png, 16)
        require(400 <= w <= 4096 and 200 <= h <= 4096 and ui["seen"][n] == f"{w}x{h}", "wrong screenshot bounds")
    exe = files["IntelligentArchive.exe"]
    pe, = struct.unpack_from("<I", exe, 60)
    require(exe[:2] == b"MZ" and exe[pe:pe + 6] == b"PE\0\0\x64\x86"
            and struct.unpack_from("<H", exe, pe + 24)[0] == 0x20b
            and struct.unpack_from("<H", exe, pe + 24 + 68)[0] == 2
            and struct.unpack_from("<I", exe, pe + 24 + 112 + 14 * 8)[0] != 0, "expected managed Windows x64 GUI PE")
    return receipt, files


def save_new_or_same(path, data):
    if path.exists():
        require(read_regular(path, len(data)) == data, "existing output differs: " + str(path))
    else:
        with path.open("xb") as out:
            out.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("result_zip", nargs="?", type=Path)
    mode.add_argument("--evidence", type=Path)
    parser.add_argument("--run", type=Path, default=RUN)
    parser.add_argument("--save-evidence", type=Path)
    args = parser.parse_args()
    if args.evidence and args.save_evidence:
        parser.error("save-evidence requires a returned ZIP")
    if args.evidence:
        limits = {"manifest.json": 65536, "START-VIEWER.cmd": 16384, "windows-kit.sha256": 256,
                  "windows-results.zip": 6 << 20}
        evidence = read_return_files(args.evidence, limits)
    else:
        kit = read_regular(args.run / "windows-kit/viewer-kit.zip", 64 << 20)
        sums = read_regular(args.run / "windows-kit.sha256", 256)
        require(sha256(kit).hexdigest() == sums.decode().split()[0], "changed Mac kit")
        with zipfile.ZipFile(io.BytesIO(kit)) as payload:
            manifest = payload.read("manifest.json")
            for name, expected in json.loads(manifest)["files"].items():
                require(sha256(payload.read(name)).hexdigest() == expected, "changed kit member")
            require(payload.read("aiarc_ffi.dll") == read_regular(args.run / "dist/aiarc_ffi.dll", 16 << 20),
                    "different native DLL in dist")
        evidence = {"manifest.json": manifest, "windows-kit.sha256": sums,
                    "START-VIEWER.cmd": read_regular(args.run / "windows-kit/START-VIEWER.cmd", 16384),
                    "windows-results.zip": read_regular(args.result_zip, 6 << 20)}
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "return.zip"
        raw.write_bytes(evidence["windows-results.zip"])
        receipt, outputs = verify(raw, evidence["manifest.json"], evidence["START-VIEWER.cmd"], evidence["windows-kit.sha256"])
    if not args.evidence:
        save_new_or_same(args.run / "dist/IntelligentArchive.exe", outputs["IntelligentArchive.exe"])
        for name in ("text.png", "image.png"):
            save_new_or_same(args.run / name, outputs[name])
    if args.save_evidence:
        with zipfile.ZipFile(args.save_evidence, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name, payload in sorted(evidence.items()):
                bundle.writestr(name, payload)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
