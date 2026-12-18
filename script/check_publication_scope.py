"""Reject internal paths and developer-specified private content in outgoing Git objects."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata


FORBIDDEN_DIRECTORIES = (".local-ia", "docs/internal", "docs/evidence")
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
CHUNK_SIZE = 1 << 20
HOOK = b'''#!/bin/sh
set -eu
checker=$(git config --local --get aiarc.publicationChecker)
policy=$(git config --local --get aiarc.publicationPolicy)
exec python3 -B "$checker" --repo-root "$(git rev-parse --show-toplevel)" \\
    --policy "$policy" --pre-push "$1" "$2"
'''


class PublicationError(Exception):
    pass


def normalized_path(value):
    return unicodedata.normalize("NFC", value).casefold()


def git(repo, *args, check=True):
    result = subprocess.run(
        ["git", "--no-replace-objects", "-C", str(repo), *args],
        capture_output=True, check=False, timeout=45,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
    )
    if check and result.returncode:
        # Git diagnostics can contain private paths or an authenticated remote URL.
        raise PublicationError(f"Git operation {args[0]} failed; publication check aborted")
    return result


def commit_id(repo, ref, required=True):
    result = git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}", check=False)
    if result.returncode:
        if required:
            raise PublicationError("a publication ref cannot be resolved to a commit")
        return None
    return result.stdout.decode("ascii").strip()


def install_hook(repo, policy_path):
    if policy_path is None:
        raise PublicationError("installing the pre-push hook requires its local private policy")
    hook_path = Path(os.fsdecode(git(repo, "rev-parse", "--path-format=absolute", "--git-path",
                                      "hooks/pre-push").stdout.rstrip(b"\n")))
    if hook_path.is_symlink() or (hook_path.exists() and hook_path.read_bytes() != HOOK):
        raise PublicationError("a different pre-push hook already exists; preserve it and integrate this checker")
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "config", "--local", "aiarc.publicationChecker", str(Path(__file__).resolve()))
    git(repo, "config", "--local", "aiarc.publicationPolicy", str(policy_path))
    if not hook_path.exists():
        with hook_path.open("xb") as destination:
            destination.write(HOOK)
    hook_path.chmod(0o755)


def digest_file(path):
    # Do not follow symlinks from the internal directory into unrelated user data.
    with path.open("rb") as source:
        digest = hashlib.sha256()
        for block in iter(lambda: source.read(CHUNK_SIZE), b""):
            digest.update(block)
        return digest.digest()


def load_policy(path):
    if path is None:
        return set(), (), set()
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict) or set(obj) != {"forbidden_paths", "markers", "private_content_roots"}:
        raise PublicationError("invalid local publication policy")
    for values in obj.values():
        if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
            raise PublicationError("invalid local publication policy list")
    paths = {normalized_path(v).rstrip("/") for v in obj["forbidden_paths"]}
    if any(p.startswith("/") or ".." in p.split("/") or not p.strip("/") for p in paths):
        raise PublicationError("invalid forbidden repository path")
    markers = tuple({marker.encode(encoding).lower() for marker in obj["markers"]
                     for encoding in ("utf-8", "utf-16-le", "utf-16-be")})
    hashes = set()
    for relative in obj["private_content_roots"]:
        directory = path.parent / relative
        if not directory.is_dir() or directory.is_symlink():
            raise PublicationError("local private-content directory is missing or invalid")
        for current, dirs, files in os.walk(directory, followlinks=False):
            dirs[:] = [name for name in dirs if not (Path(current) / name).is_symlink()]
            for name in files:
                candidate = Path(current) / name
                if not candidate.is_symlink() and candidate.is_file() and candidate.stat().st_size:
                    hashes.add(digest_file(candidate))
    return paths, markers, hashes


class Scanner:
    def __init__(self, repo, policy):
        self.repo = repo
        self.paths, self.markers, self.hashes = policy
        self.seen_commits = set()
        self.blob_results = {}
        self.violations = set()

    def forbidden_path(self, path):
        p = normalized_path(path)
        return any(p == rule or p.startswith(rule + "/") for rule in (*self.paths, *FORBIDDEN_DIRECTORIES))

    def record(self, commit, path, reason):
        self.violations.add((commit[:12], path, reason))

    def marker_in(self, data):
        folded = data.lower()
        return any(marker in folded for marker in self.markers)

    def scan_blob(self, batch, oid):
        if oid in self.blob_results:
            return self.blob_results[oid]
        batch.stdin.write(oid + b"\n")
        batch.stdin.flush()
        header = batch.stdout.readline().split()
        if len(header) != 3 or header[0] != oid or header[1] != b"blob":
            raise PublicationError("a tracked blob cannot be read")
        remaining = int(header[2])
        digest = hashlib.sha256()
        overlap = max((len(m) - 1 for m in self.markers), default=0)
        tail = b""
        marked = False
        while remaining:
            block = batch.stdout.read(min(remaining, CHUNK_SIZE))
            if not block:
                raise PublicationError("a tracked blob ended unexpectedly")
            remaining -= len(block)
            digest.update(block)
            if not marked and self.markers:
                window = tail + block
                marked = self.marker_in(window)
                tail = window[-overlap:] if overlap else b""
        if batch.stdout.read(1) != b"\n":
            raise PublicationError("invalid Git blob response")
        reasons = []
        if marked:
            reasons.append("local private marker")
        if digest.digest() in self.hashes:
            reasons.append("exact copy of a local internal file")
        self.blob_results[oid] = reasons
        return reasons

    @contextmanager
    def batch_reader(self):
        with subprocess.Popen(
            ["git", "--no-replace-objects", "-C", str(self.repo), "cat-file", "--batch"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
        ) as batch:
            try:
                yield batch
            finally:
                batch.stdin.close()
                batch.stdout.close()
                batch.wait(timeout=15)
            if batch.returncode:
                raise PublicationError("Git blob reader failed")

    def check_commit(self, batch, commit):
        if commit in self.seen_commits:
            return
        self.seen_commits.add(commit)
        if self.markers and self.marker_in(git(self.repo, "cat-file", "commit", commit).stdout):
            self.record(commit, "<commit metadata>", "local private marker")
        entries = git(self.repo, "ls-tree", "-rz", "--full-tree", commit).stdout.split(b"\0")
        for entry in filter(None, entries):
            meta, raw_path = entry.split(b"\t", 1)
            _, kind, oid = meta.split()
            path = raw_path.decode("utf-8", errors="surrogateescape")
            if self.markers and self.marker_in(raw_path):
                self.record(commit, "<tracked filename>", "local private marker")
            elif self.forbidden_path(path):
                self.record(commit, path, "internal path")
            elif kind == b"blob" and (self.markers or self.hashes):
                for reason in self.scan_blob(batch, oid):
                    self.record(commit, path, reason)

    def check_updates(self, heads, bases, include_history):
        with self.batch_reader() as batch:
            for obj in heads:
                head = commit_id(self.repo, obj)
                if self.markers:
                    tagged = git(self.repo, "rev-parse", "--verify", "--end-of-options",
                                 f"{obj}^{{object}}").stdout.decode("ascii").strip()
                    while git(self.repo, "cat-file", "-t", tagged).stdout.strip() == b"tag":
                        tag = git(self.repo, "cat-file", "tag", tagged).stdout
                        if self.marker_in(tag):
                            self.record(tagged, "<tag metadata>", "local private marker")
                        tagged = tag.splitlines()[0].removeprefix(b"object ").decode("ascii")
                        if not OID.fullmatch(tagged):
                            raise PublicationError("an annotated tag cannot be resolved")
                commits = [head]
                if include_history:
                    # Inspect all new commits, including material added and removed before the tip.
                    commits.extend(git(self.repo, "rev-list", head, "--not", *bases).stdout.decode("ascii").splitlines())
                for commit in commits:
                    self.check_commit(batch, commit)


def pre_push_refs(repo, remote_url, stream, scanner):
    heads = []
    remote_oids = set()
    for line in stream:
        fields = line.split()
        if len(fields) != 4 or not OID.fullmatch(fields[1]) or not OID.fullmatch(fields[3]):
            raise PublicationError("invalid pre-push ref record")
        _, local_oid, remote_ref, remote_oid = fields
        if set(local_oid) == {"0"}:
            continue  # A ref deletion cannot introduce new content.
        if scanner.marker_in(remote_ref.encode("utf-8", errors="surrogateescape")):
            raise PublicationError("local private marker in destination ref name")
        heads.append(local_oid)
        if set(remote_oid) != {"0"}:
            remote_oids.add(remote_oid)
    if not heads:
        return heads, []
    # Query the destination rather than trusting potentially stale remote-tracking refs.
    advertised = git(repo, "ls-remote", "--refs", "--", remote_url).stdout.splitlines()
    for record in advertised:
        fields = record.split(b"\t", 1)
        if len(fields) != 2 or not OID.fullmatch(fields[0].decode("ascii")):
            raise PublicationError("invalid advertised Git ref")
        remote_oids.add(fields[0].decode("ascii"))
    # Unfetched remote objects are omitted, so their ancestry cannot hide outgoing content.
    bases = {commit_id(repo, oid, required=False) for oid in remote_oids}
    return heads, sorted(bases - {None})


def github_refs(repo, event_path, event_name):
    event = json.loads(event_path.read_text(encoding="utf-8"))
    if event_name == "pull_request":
        return ["HEAD"], [commit_id(repo, event["pull_request"]["base"]["sha"])], True
    if event_name == "push":
        if event.get("deleted"):
            return [], [], False
        before = event["before"]
        if not OID.fullmatch(before):
            raise PublicationError("invalid GitHub push base")
        if set(before) != {"0"}:
            return ["HEAD"], [commit_id(repo, before)], True
        branch = event["repository"]["default_branch"]
        if event["ref"] == f"refs/heads/{branch}":
            return ["HEAD"], [], True
        default = commit_id(repo, f"refs/remotes/origin/{branch}")
        return ["HEAD"], [default], True
    if event_name in ("schedule", "workflow_dispatch"):
        return ["HEAD"], [], False
    raise PublicationError("unsupported or missing GitHub event type")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--policy", type=Path, help="local ignored JSON policy with private checks")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ref", action="append", help="inspect a Git ref or object ID (default HEAD)")
    mode.add_argument("--pre-push", nargs=2, metavar=("REMOTE", "URL"), help="read Git pre-push records on stdin")
    mode.add_argument("--github-event", type=Path, help="inspect GitHub Actions push or PR commits")
    mode.add_argument("--install-hook", action="store_true", help="install the guarded local Git pre-push hook")
    parser.add_argument("--base", action="append", default=[], help="also inspect commits not reachable from this base")
    args = parser.parse_args()
    try:
        repo = args.repo_root.resolve(strict=True)
        if args.pre_push and args.policy is None:
            raise PublicationError("the local pre-push check requires its private policy")
        policy_path = args.policy.resolve() if args.policy else None
        policy = load_policy(policy_path)
        if args.install_hook:
            install_hook(repo, policy_path)
            print("Local pre-push publication check installed.")
            return 0
        scanner = Scanner(repo, policy)
        if args.pre_push:
            heads, bases = pre_push_refs(repo, args.pre_push[1], sys.stdin, scanner)
            include_history = True
        elif args.github_event:
            heads, bases, include_history = github_refs(repo, args.github_event, os.environ.get("GITHUB_EVENT_NAME"))
        else:
            heads = args.ref or ["HEAD"]
            bases = [commit_id(repo, b) for b in args.base]
            include_history = bool(args.base)
        scanner.check_updates(heads, bases, include_history)
        for sha, path, reason in sorted(scanner.violations):
            # The matched text and contents of the private policy are never printed.
            print(f"{sha}: {path!r}: {reason}", file=sys.stderr)
        if scanner.violations:
            print(f"Publication blocked: {len(scanner.violations)} violation(s).", file=sys.stderr)
            return 1
        print(f"Publication check passed ({len(scanner.seen_commits)} commit tree(s); "
              f"{'local private policy applied' if args.policy else 'public path rules applied'}).")
        return 0
    except (PublicationError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        detail = str(error) if isinstance(error, PublicationError) else type(error).__name__
        print(f"Publication check could not complete: {detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
