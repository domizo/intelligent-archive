"""Small negative checks for the internal experiment's public byte-processing path."""

import tempfile
import unittest
from pathlib import Path

import apsw
import zstandard as zstd
from blake3 import blake3

from experiments.sqlite_poc import decode, pack, read_range


class ExperimentSafety(unittest.TestCase):
    def test_bounded_frame_and_digest(self):
        raw = b"model" * 2000
        data = zstd.ZstdCompressor().compress(raw)
        digest = blake3(raw).digest()
        self.assertEqual(decode(data, 1, len(raw), digest), raw)
        for payload, codec, size, expected in [
            (data, 1, 9 << 20, digest),
            (data, 1, len(raw) - 1, digest),
            (data + data, 1, len(raw), digest),
            (data + b"x", 1, len(raw), digest),
            (data, 1, len(raw), bytes(32)),
            (raw, 0, len(raw), bytes(32)),
            (data, 8, len(raw), digest),
        ]:
            with (
                self.subTest(codec=codec, size=size, length=len(payload)),
                self.assertRaises((ValueError, zstd.ZstdError)),
            ):
                decode(payload, codec, size, expected)

    def test_references_and_existing_output(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            src = root / "source"
            src.mkdir()
            (src / "empty").mkdir()
            (src / "a").write_bytes(b"alpha")
            (src / "b").write_bytes(b"alpha")
            out = root / "bundle.aiarc-poc"
            stats = pack(src, out)
            self.assertEqual((stats["chunks"], stats["refs"]), (1, 2))
            before = blake3(out.read_bytes()).digest()
            with self.assertRaises(FileExistsError):
                pack(src, out)
            self.assertEqual(before, blake3(out.read_bytes()).digest())
            with apsw.Connection(str(out)) as db:
                self.assertEqual(read_range(db, "a", 5, 0)[0], b"")
                for path, start, length in [
                    ("a", 6, 0),
                    ("a", 1, 5),
                    ("a", -1, 1),
                    ("missing", 0, 0),
                    ("empty", 0, 0),
                ]:
                    with self.assertRaises(ValueError):
                        read_range(db, path, start, length)
                db.execute("UPDATE payloads SET data=?", (b"other",))
                with self.assertRaises(ValueError):
                    read_range(db, "a", 0, 1)

    def test_special_input(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            src = root / "source"
            src.mkdir()
            (src / "link").symlink_to(root)
            with self.assertRaises(ValueError):
                pack(src, root / "invalid.aiarc-poc")
            self.assertFalse((root / "invalid.aiarc-poc").exists())
            with self.assertRaises(ValueError):
                pack(src, src / "self.aiarc-poc")


if __name__ == "__main__":
    unittest.main()
