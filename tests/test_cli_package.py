"""Regression checks for the package verifier, using synthetic in-memory files."""
import hashlib
import io
from pathlib import Path
import stat
import tarfile
import tempfile
import unittest
import zipfile

import cli_package as checker


class PackageChecks(unittest.TestCase):
    def test_checksum_must_be_unambiguous_and_match_before_unpacking(self):
        name = "aiarc-v1.2.3-rc.1-windows-x86_64.zip"
        raw = b"checksum test"
        digest = hashlib.sha256(raw).hexdigest()
        line = f"{digest}  {name}\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / name).write_bytes(raw)
            manifest = root / "SHA256SUMS"
            manifest.write_text(line, encoding="ascii")
            self.assertEqual(checker.checked_package(root, name), (raw, digest))
            for invalid in (line.upper(), line + line.upper(), line.replace(digest, "0" * 64), "bad line\n"):
                with self.subTest(manifest=invalid):
                    manifest.write_text(invalid, encoding="ascii")
                    with self.assertRaises(ValueError):
                        checker.checked_package(root, name)

    def test_zip_requires_canonical_unique_regular_files(self):
        prefix = "aiarc-v1.2.3-windows-x86_64"
        required = sorted(checker.NOTICES | {"LICENSE", "README.txt", "aiarc.exe"})
        for replacements, extra, mode in [({}, [], stat.S_IFREG), ({"LICENSE": "license"}, [], stat.S_IFREG),
                                          ({}, ["third-party-licenses/Inventory.json"], stat.S_IFREG),
                                          ({}, ["third-party-licenses/extra.txt"], stat.S_IFLNK),
                                          ({}, ["third-party-licenses/AUX.txt"], stat.S_IFREG)]:
            with self.subTest(replacements=replacements, extra=extra, mode=mode):
                payload = io.BytesIO()
                with zipfile.ZipFile(payload, "w") as archive:
                    for path in required + extra:
                        info = zipfile.ZipInfo(prefix + "/" + replacements.get(path, path))
                        info.external_attr = (mode if path in extra else stat.S_IFREG) << 16
                        archive.writestr(info, b"fixture")
                with tempfile.TemporaryDirectory() as tmp:
                    args = (payload.getvalue(), prefix, ".zip", "aiarc.exe", Path(tmp))
                    if extra or replacements:
                        with self.assertRaises(ValueError):
                            checker.unpack(*args)
                    else:
                        checker.unpack(*args)

    def test_tar_executable_must_be_runnable_and_regular(self):
        prefix = "aiarc-v1.2.3-linux-x86_64"
        for mode, kind in ((0o644, tarfile.REGTYPE), (0o755, tarfile.LNKTYPE)):
            with self.subTest(mode=mode, kind=kind):
                payload = io.BytesIO()
                with tarfile.open(fileobj=payload, mode="w:gz") as archive:
                    member = tarfile.TarInfo(prefix + "/aiarc")
                    member.type, member.mode, member.size = kind, mode, 1
                    archive.addfile(member, io.BytesIO(b"x"))
                with tempfile.TemporaryDirectory() as tmp:
                    with self.assertRaisesRegex(ValueError, "missing executable permission|unsupported tar entry"):
                        checker.unpack(payload.getvalue(), prefix, ".tar.gz", "aiarc", Path(tmp))


if __name__ == "__main__":
    unittest.main()
