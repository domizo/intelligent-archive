"""Exercise the public documentation link checker in a temporary Git repository."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import quote


CHECKER = Path(__file__).resolve().parents[1] / "script/check_doc_links.py"
EXTERNAL_REFERENCE = "https://example.invalid/reference"
LEGACY_REPOSITORY = "https://github.com/domizo/intelligent-archive-legacy"
HISTORICAL_COMMIT = "0123456789abcdef0123456789abcdef01234567"


class DocumentationLinkTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name).resolve()
        self.repo = self.cwd / "public snapshot"
        self.repo.mkdir()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            PYTHONIOENCODING="utf-8",
        )
        # The checker must follow --repo-root, not the caller's working directory.
        (self.cwd / "README.md").write_text("[Decoy](bad-caller-path.md)\n", encoding="utf-8")
        self.git("init", "--quiet", "--template=")
        self.write("README.md", "# English\n\n[Get started](docs/start.md#get-started)\n")
        self.write("README.ja.md", "# 日本語\n\n[使い方](docs/start.ja.md#はじめに)\n")
        self.write("docs/start.md", "# Get started\n\n[Verification](details.md#verification)\n")
        self.write(
            "docs/start.ja.md",
            f"# はじめに\n\n[検証結果](details.md#{quote('日本語の節')})\n",
        )
        self.write(
            "docs/details.md",
            "# Verification\n\n"
            "## 日本語の節\n\n"
            "[Example file](fixtures/example%20file.txt)\n"
            f"[External reference]({EXTERNAL_REFERENCE})\n\n"
            f"Historical commit: `{HISTORICAL_COMMIT}`.\n\n"
            "```text\n[Example link syntax](ignored-code-path.md)\n```\n",
        )
        self.write("docs/fixtures/example file.txt", "A tracked synthetic fixture.\n")
        self.git("add", "--all")
        self.git(
            "-c", "user.name=Documentation Fixture",
            "-c", "user.email=docs-fixture@example.invalid",
            "-c", "commit.gpgsign=false",
            "commit", "--quiet", "-m", "Add documentation fixture",
        )

    def git(self, *args):
        subprocess.run(
            ["git", *args], cwd=self.repo, env=self.env,
            capture_output=True, check=True, timeout=10,
        )

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def append_to_details(self, text):
        details = self.repo / "docs/details.md"
        with details.open("a", encoding="utf-8") as stream:
            stream.write("\n" + text)

    def check_links(self, *args):
        result = subprocess.run(
            [sys.executable, str(CHECKER), "--repo-root", str(self.repo), *args],
            cwd=self.cwd, env=self.env, capture_output=True,
            encoding="utf-8", check=False, timeout=10,
        )
        # Display expected detection diagnostics in CI.
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        return result

    def test_bilingual_roots_reach_nested_markdown_and_utf8_heading(self):
        manifest = self.cwd / "links.json"
        result = self.check_links("--manifest", str(manifest))
        self.assertEqual(result.returncode, 0, result.stderr)
        inventory = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(inventory["documents"], 5)
        self.assertEqual(inventory["external_urls"], {
            EXTERNAL_REFERENCE: [{"path": "docs/details.md", "line": 6}],
        })

    def test_reports_missing_tracked_path_and_heading_in_nested_document(self):
        # The file exists locally but is deliberately absent from the Git index.
        self.write("docs/worktree-only.txt", "This file is not in a public checkout.\n")
        self.append_to_details(
            "[Missing path](missing.txt)\n"
            "[Untracked path](worktree-only.txt)\n"
            "[Missing heading](start.md#missing-section)\n"
        )
        result = self.check_links()
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr, r"docs/details\.md:\d+: .*missing\.txt")
        self.assertRegex(result.stderr, r"docs/details\.md:\d+: .*worktree-only\.txt")
        self.assertRegex(result.stderr, r"docs/details\.md:\d+: .*missing-section")

    def test_rejects_private_legacy_link_in_nested_document_offline(self):
        self.append_to_details(
            f"[Old private checkout]({LEGACY_REPOSITORY}/commit/{HISTORICAL_COMMIT})\n"
        )
        result = self.check_links()
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr, r"docs/details\.md:\d+: .*intelligent-archive-legacy")


class ExternalLinkResultTests(unittest.TestCase):
    def test_keeps_http_404_failure_when_another_site_challenges_the_checker(self):
        external = runpy.run_path(str(CHECKER.with_name("check_doc_external_links.py")))
        adobe = external["ADOBE_PSD"]
        problem = "https://example.invalid/missing"
        report = {
            "error_map": {"targets.html": [
                {"url": adobe, "status": {"code": 403, "text": "HTTP 403"}},
                {"url": problem, "status": {"code": 404, "text": "HTTP 404"}},
            ]},
            "timeout_map": {},
            "redirect_map": {},
            "errors": 2,
            "timeouts": 0,
            "unknown": 0,
            "unsupported": 0,
            "successful": 0,
        }
        failures, challenges = external["assess"](report, 2)
        self.assertEqual(failures, [(problem, "HTTP 404")])
        self.assertEqual(set(challenges), {adobe})


class ReleaseRequestTests(unittest.TestCase):
    def test_release_token_is_used_only_on_the_fixed_github_api(self):
        checker = runpy.run_path(str(CHECKER))
        release_body = checker["release_body"]
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = json.dumps({
            "tag_name": "v0.2.0", "draft": False, "body_html": "<h2>Release notes</h2>",
        }).encode()
        builder = MagicMock(return_value=opener)
        with patch.dict(os.environ, {"DOC_LINKS_RELEASE_TOKEN": "test-only-token"}):
            with patch.dict(release_body.__globals__, {"build_opener": builder}):
                release_body("v0.2.0")
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url,
                         "https://api.github.com/repos/domizo/intelligent-archive/releases/tags/v0.2.0")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-only-token")
        self.assertIsInstance(builder.call_args.args[1], checker["NoRedirect"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
