"""Verify the publication check against synthetic repositories and private policies."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


CHECKER = Path(__file__).resolve().parents[1] / "script/check_publication_scope.py"
MARKER = "synthetic-internal-research-731"
ZERO = "0" * 40


class PublicationScopeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "source repository"
        self.repo.mkdir()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PYTHONIOENCODING="utf-8")
        self.git("init", "--quiet", "--template=", "-b", "main")
        self.write(".gitignore", "/docs/internal/\n/.local-ia/\n")
        self.write("README.md", "Public information\n")
        self.initial = self.commit("Initial public content")
        self.private = self.root / "private"
        self.private.mkdir()
        self.secret = b"An exact private file with non-obvious content.\n"
        (self.private / "note.txt").write_bytes(self.secret)
        self.policy = self.root / "policy.json"
        self.policy.write_text(json.dumps({"forbidden_paths": ["docs/old-internal.md"], "markers": [MARKER],
                                           "private_content_roots": ["private"]}))

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env,
                              capture_output=True, check=True, text=True, timeout=15).stdout.strip()

    def write(self, name, message):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(message, bytes):
            path.write_bytes(message)
        else:
            path.write_text(message, encoding="utf-8")

    def commit(self, message):
        self.git("add", "-A")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", message)
        return self.git("rev-parse", "HEAD")

    def check(self, *args, policy=False, stdin=None, env=None):
        arguments = [sys.executable, "-B", str(CHECKER), "--repo-root", str(self.repo), *args]
        if policy:
            arguments.extend(["--policy", str(self.policy)])
        return subprocess.run(arguments, cwd=self.root, env=env or self.env,
                              input=stdin, capture_output=True, encoding="utf-8", timeout=30)

    def blocked(self, result, reason):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(reason, result.stderr)
        self.assertNotIn(MARKER, result.stderr)
        self.assertNotIn(self.secret.decode().strip(), result.stderr)

    def set_remote(self, ref="main"):
        remote = self.root / "simulated public destination.git"
        self.git("init", "--bare", "--quiet", "--template=", str(remote))
        self.git("push", "--quiet", str(remote), f"HEAD:refs/heads/{ref}")
        return str(remote)

    def pre_push(self, remote, head, name="topic", previous=ZERO):
        line = f"refs/heads/{name} {head} refs/heads/{name} {previous}\n"
        return self.check("--pre-push", "origin", remote, policy=True, stdin=line)

    def test_checks_committed_tree_not_ignored_working_files(self):
        self.write("docs/internal/planning.md", MARKER)
        self.assertEqual(self.check(policy=True).returncode, 0)
        self.git("add", "-f", "docs/internal/planning.md")
        self.commit("Ignored path accidentally committed")
        self.blocked(self.check(), "internal path")

    def test_historical_private_path_and_case_variant(self):
        self.write("docs/OLD-INTERNAL.md", "Previous private material")
        self.commit("Restore an excluded historical path")
        self.blocked(self.check(policy=True), "internal path")

    def test_copied_private_content_with_unrelated_filename(self):
        self.write("docs/renamed.txt", self.secret)
        self.commit("Copy an internal file")
        self.blocked(self.check(policy=True), "exact copy of a local internal file")

    def test_private_marker_content_and_commit_metadata_without_disclosure(self):
        # Split the marker across the scanner's read boundary.
        self.write("README.md", b"x" * ((1 << 20) - 5) + MARKER.upper().encode())
        self.commit("Private marker in content")
        self.blocked(self.check(policy=True), "local private marker")
        self.write("README.md", "New public content")
        self.commit(MARKER)
        self.blocked(self.check(policy=True), "<commit metadata>")

    def test_private_marker_in_filename(self):
        self.write(f"docs/{MARKER}.md", "Otherwise public text")
        self.commit("Private title in filename")
        self.blocked(self.check(policy=True), "<tracked filename>")

    def test_outgoing_history_includes_added_then_removed_internal_file(self):
        remote = self.set_remote()
        self.git("switch", "-c", "topic")
        self.write("docs/leaked.md", MARKER)
        self.commit("Copy private text")
        (self.repo / "docs/leaked.md").unlink()
        head = self.commit("Remove private text")
        self.assertEqual(self.check(policy=True).returncode, 0)
        self.blocked(self.pre_push(remote, head), "local private marker")

    def test_existing_public_history_is_excluded_but_tip_is_checked(self):
        self.write("docs/old-internal.md", "Formerly published fixture")
        old = self.commit("Legacy published content")
        (self.repo / "docs/old-internal.md").unlink()
        clean = self.commit("Remove legacy document")
        remote = self.set_remote()
        self.git("switch", "-c", "topic")
        self.write("docs/public.md", "New public documentation")
        head = self.commit("New public file")
        result = self.pre_push(remote, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.blocked(self.pre_push(remote, old), "internal path")
        result = self.pre_push(remote, clean)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_existing_branch_push_with_range_and_deletion(self):
        remote = self.set_remote()
        self.write("docs/internal/new.md", "Hidden")
        self.git("add", "-f", "docs/internal/new.md")
        self.commit("Private intermediate tree")
        (self.repo / "docs/internal/new.md").unlink()
        head = self.commit("Remove internal file")
        self.blocked(self.pre_push(remote, head, "main", self.initial), "internal path")
        result = self.pre_push(remote, ZERO, "deleted-branch", self.initial)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_policy_or_unreachable_destination_blocks_local_push(self):
        line = f"refs/heads/main {self.initial} refs/heads/main {ZERO}\n"
        result = self.check("--pre-push", "origin", "missing-repository", stdin=line)
        self.blocked(result, "requires its private policy")
        result = self.check("--pre-push", "origin", "missing-repository", policy=True, stdin=line)
        self.blocked(result, "ls-remote failed")

    def test_private_marker_in_destination_ref(self):
        remote = self.set_remote()
        self.blocked(self.pre_push(remote, self.initial, MARKER), "local private marker in destination ref name")

    def test_github_push_checks_intermediate_commits(self):
        self.write("docs/internal/intermediate.md", "Hidden")
        self.git("add", "-f", "docs/internal/intermediate.md")
        self.commit("Private intermediate tree")
        (self.repo / "docs/internal/intermediate.md").unlink()
        head = self.commit("Remove internal file")
        event = self.root / "github-event.json"
        event.write_text(json.dumps({"before": self.initial, "after": head, "ref": "refs/heads/main",
                                     "repository": {"default_branch": "main"}}))
        result = self.check("--github-event", str(event), env={**self.env, "GITHUB_EVENT_NAME": "push"})
        self.blocked(result, "internal path")

    def test_github_new_branch_uses_public_base(self):
        self.write("docs/internal/previously-public.md", "Old fixture")
        self.git("add", "-f", "docs/internal/previously-public.md")
        self.commit("Old private tree")
        (self.repo / "docs/internal/previously-public.md").unlink()
        base = self.commit("Clean public main")
        self.git("update-ref", "refs/remotes/origin/main", base)
        self.git("switch", "-c", "topic")
        self.write("README.md", "New public content")
        head = self.commit("New topic")
        event = self.root / "github-event.json"
        event.write_text(json.dumps({"before": ZERO, "after": head, "ref": "refs/heads/topic",
                                     "repository": {"default_branch": "main"}}))
        result = self.check("--github-event", str(event), env={**self.env, "GITHUB_EVENT_NAME": "push"})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_annotated_tag_marker(self):
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "tag.gpgSign=false", "tag", "-a", "review", "-m", MARKER)
        result = self.check("--ref", "review", policy=True)
        self.blocked(result, "<tag metadata>")

    def test_installed_hook_blocks_real_push_and_allows_public_update(self):
        remote = self.set_remote()
        result = self.check("--install-hook", policy=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.check("--install-hook", policy=True).returncode, 0)
        self.git("remote", "add", "origin", remote)
        self.write("README.md", MARKER)
        self.commit("Attempt to copy internal text")
        result = subprocess.run(["git", "push", "origin", "main"], cwd=self.repo, env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.blocked(result, "local private marker")
        self.assertEqual(self.git("rev-parse", "main", cwd=remote), self.initial)
        # Create a clean change from the public parent; the rejected history stays local.
        self.git("switch", "-c", "clean", self.initial)
        self.write("README.md", "Revised public text")
        clean = self.commit("Public update")
        self.git("push", "origin", "clean:refs/heads/main")
        self.assertEqual(self.git("rev-parse", "main", cwd=remote), clean)

    def test_existing_custom_hook_is_not_overwritten(self):
        hook = self.repo / ".git/hooks/pre-push"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_bytes(b"#!/bin/sh\nexit 0\n")
        original = hook.read_bytes()
        self.blocked(self.check("--install-hook", policy=True), "different pre-push hook already exists")
        self.assertEqual(hook.read_bytes(), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
