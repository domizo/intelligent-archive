"""Check the offline notice payloads against the distribution build profiles."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "script"))
import stage_dependency_notices as notices


class DependencyNotices(unittest.TestCase):
    def read_profile(self, features, cli_only):
        count, files = notices.distribution_files(features, cli_only)
        inventory = json.loads(files["inventory.json"])
        entries = {(package["name"], package["version"]): package for package in inventory["packages"]}
        self.assertEqual(count, len(entries))
        self.assertEqual(inventory["target"], "aarch64-apple-darwin")
        self.assertEqual(inventory["cargo_lock_sha256"], hashlib.sha256((ROOT / "Cargo.lock").read_bytes()).hexdigest())
        self.assertEqual(
            inventory["rust_standard_library"]["notice_sha256"],
            hashlib.sha256(files["RUST-STANDARD-LIBRARY.html"]).hexdigest(),
        )
        self.assertIn(b"Copyright notices for The Rust Standard Library", files["RUST-STANDARD-LIBRARY.html"])
        for data in files.values():
            for private in (str(ROOT).encode(), str(Path.home()).encode(), b"file://", b".local-ia/"):
                self.assertNotIn(private, data)
        self.assertTrue(all(package["notices"] for package in entries.values()))
        for name, version in entries:
            self.assertIn(f"\n{name} {version}\n".encode(), files["THIRD-PARTY-NOTICES.txt"])
        return entries, files["THIRD-PARTY-NOTICES.txt"]

    def test_distribution_dependency_profiles_and_native_notices(self):
        gui, gui_text = self.read_profile("mcp", False)
        mcp, _ = self.read_profile("mcp", True)
        all_features, all_text = self.read_profile("all", True)

        self.assertEqual({key for key, package in gui.items() if "aiarc-cli" in package["builds"]}, mcp.keys())
        self.assertTrue(mcp.keys() < gui.keys())
        self.assertTrue(mcp.keys() < all_features.keys())
        self.assertTrue(all(package["builds"].keys() == {"aiarc-cli"} for package in mcp.values()))
        self.assertNotIn("aws-lc-sys", {name for name, _ in gui})
        self.assertNotIn("serde_derive", {name for name, _ in gui})
        self.assertIn(b"Blue Oak Model License", gui_text)
        self.assertIn(b"--- zstd/LICENSE ---", gui_text)
        self.assertIn(b"--- README.md (bundled SQLite notice excerpt) ---", gui_text)
        self.assertIn(b"SQLite is in the public domain", gui_text)
        self.assertIn(b"--- aws-lc/LICENSE ---", all_text)
        self.assertIn(b"--- aws-lc/third_party/fiat/LICENSE ---", all_text)

    def test_existing_output_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            existing = output / "THIRD-PARTY-NOTICES.txt"
            existing.write_text("existing", encoding="utf-8")
            run = subprocess.run(
                [sys.executable, "-B", notices.__file__, "--output", tmp, "--cli-features", "mcp"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("must not already exist", run.stderr)
            self.assertEqual(existing.read_text(encoding="utf-8"), "existing")

    def test_requires_notice_text_from_package_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "crate"
            root.mkdir()
            package = {
                "manifest_path": str(root / "Cargo.toml"), "name": "test-crate",
                "license": "MIT", "license_file": None, "links": None,
            }
            (root / "AUTHORS").write_text("Upstream authors", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "has no license text"):
                notices.package_notices(package, set())

            external = Path(tmp) / "external.txt"
            external.write_text("Private file", encoding="utf-8")
            package["license_file"] = "../external.txt"
            with self.assertRaisesRegex(ValueError, "outside the packaged sources"):
                notices.package_notices(package, set())

    def test_new_native_dependency_needs_notice_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = {
                "manifest_path": str(root / "Cargo.toml"), "name": "test-crate",
                "license": "MIT", "license_file": None, "links": "example-native-library",
            }
            (root / "LICENSE").write_text("Upstream permit", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "native component .* needs a notice review"):
                notices.package_notices(package, set())


if __name__ == "__main__":
    unittest.main()
