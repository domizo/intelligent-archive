#!/usr/bin/env python3
"""Audit documentation reachable from both READMEs. HTTP is opt-in for release notes."""
import argparse
from collections import defaultdict, deque
from functools import lru_cache
from html.parser import HTMLParser
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
import sys
import unicodedata
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from markdown_it import MarkdownIt


REPOSITORY = "domizo/intelligent-archive"
WEB = "https://github.com/" + REPOSITORY
REPO_HOSTS = {"github.com", "www.github.com", "api.github.com", "raw.githubusercontent.com",
              "raw.github.com", "codeload.github.com", "githubusercontent.com",
              "objects.githubusercontent.com"}
ROOTS = ("README.md", "README.ja.md")


class HtmlTargets(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = []
        self.anchors = set()
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag in {"a", "img", "source", "video", "audio"}:
            for attr in ("href", "src", "poster"):
                if fields.get(attr):
                    self.links.append((self.getpos()[0], fields[attr]))
        for attr in ("id", "name"):
            if fields.get(attr):
                self.anchors.add(fields[attr])


def markdown_targets(parser, source):
    tokens = parser.parse(source)
    links, anchors, headings = [], set(), set()
    for index, token in enumerate(tokens):
        line = token.map[0] + 1 if token.map else 1
        if token.type == "heading_open":
            children = tokens[index + 1].children or []
            title = "".join(t.content for t in children if t.type in {"text", "code_inline", "image"})
            stem = "".join(c for c in title.lower() if c in " -_" or
                           unicodedata.category(c)[0] in "LNMS").replace(" ", "-")
            slug, counter = stem, 0
            while slug in headings:
                counter += 1
                slug = f"{stem}-{counter}"
            headings.add(slug)
        for part in [token, *(token.children or [])]:
            if part.type in {"html_inline", "html_block"}:
                html = HtmlTargets(part.content)
                anchors.update(html.anchors)
                links.extend((line + n - 1, target) for n, target in html.links)
            elif part.type in {"link_open", "image"}:
                links.append((line, part.attrGet("href" if part.type == "link_open" else "src")))
            elif part.type in {"softbreak", "hardbreak"}:
                line += 1
    return links, anchors | headings


def safe_text(value):
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise ValueError("control character in link")
    return value


def legacy_url(host, path):
    if host not in REPO_HOSTS:
        return False
    parts = [part.casefold().removesuffix(".git") for part in path.split("/") if part]
    return any(parts[i:i + 2] == ["domizo", "intelligent-archive-legacy"] for i in range(len(parts)))


def is_loopback(host):
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or (isinstance(address, ipaddress.IPv6Address)
                                   and address.ipv4_mapped is not None and address.ipv4_mapped.is_loopback)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def release_body(tag):
    # Use the job's read token only for the fixed GitHub API origin, without redirects.
    headers = {"Accept": "application/vnd.github.html+json", "User-Agent": "aiarc-doc-links"}
    if token := os.environ.get("DOC_LINKS_RELEASE_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    request = Request("https://api.github.com/repos/" + REPOSITORY + "/releases/tags/" + quote(tag, safe=""),
                      headers=headers)
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=15) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("release JSON exceeds 2 MiB")
    data = json.loads(raw)
    if (not isinstance(data, dict) or data.get("tag_name") != tag or data.get("draft") is not False
            or not isinstance(data.get("body_html"), str)):
        raise ValueError("unexpected GitHub release response")
    # Release headings do not automatically receive repository Markdown heading IDs.
    return HtmlTargets(data["body_html"])


class Audit:
    def __init__(self, root, include_releases):
        self.root = root.resolve()
        self.include_releases = include_releases
        self.parser = MarkdownIt("gfm-like")
        self.parser.linkify.set({"fuzzy_link": False, "fuzzy_email": False, "fuzzy_ip": False})
        self.queue = deque(("HEAD", path) for path in ROOTS)
        self.visited = set()
        self.external_urls = defaultdict(list)
        self.errors = []
        self.count = 0
        self.release_tags = set()
        self.release_anchors = defaultdict(list)

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True,
                                env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0"))
        if result.returncode:
            raise ValueError("cannot read requested Git tree or object")
        return result.stdout

    @lru_cache(maxsize=None)
    def tree(self, ref):
        output = self.git("ls-tree", "-rz", "--full-tree", ref)
        files = {}
        directories = set()
        for entry in output.rstrip(b"\0").split(b"\0") if output else []:
            meta, name = entry.split(b"\t", 1)
            path = name.decode("utf-8", "surrogateescape")
            mode, _, oid = meta.decode().split()
            files[path] = mode, oid
            directories.update(str(parent) for parent in PurePosixPath(path).parents)
        return files, directories

    @lru_cache(maxsize=None)
    def document(self, ref, path):
        files, _ = self.tree(ref)
        if path not in files or not files[path][0].startswith("100"):
            raise ValueError("document is not a tracked regular file")
        if ref == "HEAD":
            file = self.root / path
            if file.resolve(strict=True) != file:
                raise ValueError("document path traverses a symbolic link")
            source = file.read_text(encoding="utf-8")
        else:
            source = self.git("cat-file", "blob", files[path][1]).decode("utf-8")
        return markdown_targets(self.parser, source)

    @lru_cache(maxsize=None)
    def resolve_ref(self, name):
        if name in {"main", "HEAD", "refs/heads/main"}:
            return "HEAD"
        # A user-controlled ref must never become an option, revision expression or pathspec.
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", name) or ".." in name or "//" in name:
            return None
        if name.startswith("refs/heads/") or name.startswith("refs/tags/"):
            refs = [name]
        else:
            refs = [f"refs/tags/{name}", f"refs/heads/{name}", f"refs/remotes/origin/{name}"]
            if re.fullmatch("[0-9a-fA-F]{7,64}", name):
                refs.append(name)
        for candidate in refs:
            try:
                return self.git("rev-parse", "--verify", "--end-of-options", candidate + "^{commit}").decode().strip()
            except ValueError:
                continue
        return None

    def github_file(self, host, path):
        parts = path.strip("/").split("/")
        if len(parts) < 3 or "/".join(parts[:2]).lower() != REPOSITORY:
            return None
        if host in {"raw.githubusercontent.com", "raw.github.com"}:
            ref_path = parts[2:]
        elif host in {"github.com", "www.github.com"} and parts[2] in {"blob", "tree", "raw"}:
            ref_path = parts[3:]
        else:
            return None
        # Longest matching ref also handles tags and branch names containing a slash.
        for end in range(1, len(ref_path) + 1):
            if ref_path[end - 1] in {"", ".", ".."}:
                raise ValueError("invalid path in GitHub file URL")
        for end in range(len(ref_path), 0, -1):
            ref = self.resolve_ref("/".join(ref_path[:end]))
            if ref is not None:
                return ref, "/".join(ref_path[end:]) or "."
        raise ValueError("unknown Git ref in GitHub file URL (check out the referenced history and tags)")

    def local(self, ref, path, fragment):
        files, dirs = self.tree(ref)
        if path in dirs:
            for child in sorted(files):
                if posixpath.dirname(child) == ("" if path == "." else path) and child.lower().endswith(".md"):
                    self.queue.append((ref, child))
            if fragment:
                candidates = [posixpath.join(path, filename).removeprefix("./") for filename in ROOTS]
                readme = next((candidate for candidate in candidates if candidate in files), None)
                if readme is None:
                    raise ValueError("directory has no README for this fragment")
                self.local(ref, readme, fragment)
            return
        if path not in files:
            raise ValueError("target absent from tracked Git tree")
        if not files[path][0].startswith("100"):
            raise ValueError("target is not a regular tracked file")
        if ref == "HEAD":
            file = self.root / path
            if not file.is_file() or file.resolve() != file:
                raise ValueError("target missing or traverses a symbolic link in the checkout")
        if path.lower().endswith(".md"):
            self.queue.append((ref, path))
            if fragment:
                _, ids = self.document(ref, path)
                if fragment not in ids and fragment.removeprefix("user-content-") not in ids:
                    raise ValueError("heading or explicit anchor not found")

    def follow(self, ref, source, line, href, release=None):
        if not href:
            return
        self.count += 1
        safe_text(href)
        parsed = urlsplit(href)
        path = safe_text(unquote(parsed.path))
        fragment = safe_text(unquote(parsed.fragment))
        safe_text(unquote(parsed.query))
        if release and not parsed.netloc and not parsed.scheme and (path or parsed.query):
            href = urljoin(WEB + "/releases/tag/" + quote(release, safe=""), href)
            parsed = urlsplit(href)
            path = safe_text(unquote(parsed.path))
        if release and not path and not parsed.scheme and not parsed.netloc:
            if fragment:
                self.release_anchors[release].append((source, line, fragment))
            return
        host = safe_text(unquote(parsed.hostname or "")).lower().rstrip(".")
        if legacy_url(host, path) or legacy_url(host, unquote(path)):
            raise ValueError("link to the private legacy repository")
        if parsed.scheme or parsed.netloc:
            if parsed.scheme not in {"http", "https", ""} or not host or is_loopback(host):
                return
            if parsed.username is not None or parsed.password is not None:
                raise ValueError("credentials in an HTTP link")
            url = ("https:" + href) if not parsed.scheme else href
            target = self.github_file(host, path)
            if target is not None:
                self.local(*target, fragment)
                return
            location = {"path": source, "line": line}
            if location not in self.external_urls[url]:
                self.external_urls[url].append(location)
            prefix = "/" + REPOSITORY + "/releases/tag/"
            if self.include_releases and host in {"github.com", "www.github.com"} and path.lower().startswith(prefix):
                tag = path[len(prefix):].rstrip("/")
                if not tag or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", tag) or ".." in tag or "//" in tag:
                    raise ValueError("invalid GitHub release tag")
                self.release_tags.add(tag)
                if fragment:
                    self.release_anchors[tag].append((source, line, fragment))
            return
        # A repository-rooted or relative URL must remain inside the tracked tree.
        if path:
            base = "" if path.startswith("/") else posixpath.dirname(source)
            destination = posixpath.normpath(posixpath.join(base, path.lstrip("/")))
        else:
            destination = source
        if destination == ".." or destination.startswith("../"):
            raise ValueError("link escapes the repository root")
        self.local(ref, destination, fragment)

    def check_links(self, ref, source, links, release=None):
        for line, href in links:
            try:
                self.follow(ref, source, line, href, release)
            except (OSError, ValueError, UnicodeError) as error:
                # Preserve the source location without printing credentials from rejected links.
                display = "<redacted URL>" if re.match(r"^(?:https?:)?//[^/?#]*@", href, re.I) else ascii(href)
                self.errors.append(f"{source}:{line}: {error} ({display})")

    def run(self):
        release_ids = {}
        while self.queue or self.release_tags - release_ids.keys():
            while self.queue:
                ref, path = self.queue.popleft()
                if (ref, path) in self.visited:
                    continue
                self.visited.add((ref, path))
                try:
                    links, _ = self.document(ref, path)
                except (OSError, ValueError) as error:
                    self.errors.append(f"{path}:1: {error}")
                    continue
                self.check_links(ref, path, links)
            for tag in sorted(self.release_tags - release_ids.keys()):
                source = "releases/tag/" + tag
                release_ids[tag] = set()
                try:
                    html = release_body(tag)
                except (OSError, ValueError) as error:
                    self.errors.append(f"{source}:1: unable to read public release: {error}")
                    continue
                release_ids[tag] = html.anchors | {s.removeprefix("user-content-") for s in html.anchors}
                self.check_links("HEAD", source, html.links, tag)
        for tag, references in self.release_anchors.items():
            for source, line, fragment in references:
                if fragment not in release_ids[tag]:
                    self.errors.append(f"{source}:{line}: missing rendered release anchor {ascii(fragment)}")
        return {"documents": len(self.visited) + len(release_ids), "links": self.count,
                "external_urls": dict(sorted(self.external_urls.items()))}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    cli.add_argument("--manifest", type=Path)
    cli.add_argument("--include-public-releases", action="store_true")
    args = cli.parse_args()
    try:
        audit = Audit(args.repo_root, args.include_public_releases)
        data = audit.run()
        if args.manifest is not None:
            args.manifest.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        cli.exit(1, f"Documentation audit: {error}\n")
    for issue in audit.errors:
        print(issue, file=sys.stderr)
    print(f"Checked {data['documents']} documents and {data['links']} links, "
          f"{len(data['external_urls'])} distinct external URLs, {len(audit.errors)} issues.")
    return int(bool(audit.errors))


if __name__ == "__main__":
    sys.exit(main())
