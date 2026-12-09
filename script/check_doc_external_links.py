#!/usr/bin/env python3
"""Run the pinned Lychee CLI against the public destinations found by check_doc_links."""
import argparse
import html
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit


# The publisher's browser-accessible PSD specification rejects anonymous bots.
ADOBE_PSD = "https://www.adobe.com/devnet-apps/photoshop/fileformatashtml/"
APPLE_FORUM = "https://developer.apple.com/forums/thread/130560"
NONPUBLIC_HOSTS = r"^https?://(?:[^/:?#]+\.)?(?:localhost|[^/:?#]+\.(?:example|internal|invalid|local|localhost|test))(?::[0-9]+)?(?:[/?#]|$)"


def entries(report, name):
    for results in report[name].values():
        yield from results


def assess(report, exit_code):
    failures = []
    challenges = {}
    errors = list(entries(report, "error_map"))
    timeouts = list(entries(report, "timeout_map"))
    for result in errors + timeouts:
        url, status = result["url"], result["status"]
        if url == ADOBE_PSD and status.get("code") == 403:
            challenges[url] = "Adobe denied the automated request (HTTP 403)"
        else:
            failures.append((url, status["text"]))
    for result in entries(report, "redirect_map"):
        if result["origin"] != APPLE_FORUM:
            continue
        for redirect in result["redirects"]:
            target = urlsplit(redirect["url"])
            if target.hostname == "developer.apple.com" and target.path.startswith("/forums/verify-human/"):
                challenges[APPLE_FORUM] = "Apple redirected the request to human verification"
                break
    if report["unknown"] or report["unsupported"]:
        raise ValueError("Lychee returned unknown or unsupported destinations")
    if report["errors"] != len(errors) or report["timeouts"] != len(timeouts):
        raise ValueError("Lychee did not provide a diagnostic for every failed request")
    if exit_code == 2 and not (errors or timeouts):
        raise ValueError("Lychee reported a failure without link diagnostics")
    if report["successful"] + len(errors) + len(timeouts) == 0:
        raise ValueError("Lychee checked no public destinations")
    return failures, challenges


def run_lychee(binary, urls):
    # Generate a data-only HTML input. URLs never become command arguments or shell text.
    with TemporaryDirectory(prefix="aiarc-external-links-") as work:
        targets = Path(work) / "targets.html"
        targets.write_text("".join(
            f'<a href="{html.escape(url, quote=True)}">Link</a>\n' for url in urls
        ), encoding="utf-8")
        result_path = Path(work) / "results.json"
        env = {key: value for key, value in os.environ.items()
               if key not in {"GITHUB_TOKEN", "GH_TOKEN", "LYCHEE_GITHUB_TOKEN", "DOC_LINKS_RELEASE_TOKEN"}}
        result = subprocess.run([
            str(binary.resolve()), "--no-progress", "--verbose", "--format", "json",
            "--output", str(result_path), "--scheme", "https", "--scheme", "http",
            "--method", "get", "--exclude-all-private", "--exclude", NONPUBLIC_HOSTS,
            "--include-fragments=anchor-only", "--timeout", "20", "--max-retries", "1",
            "--retry-wait-time", "2", "--max-concurrency", "8", str(targets),
        ], env=env, cwd=work, capture_output=True, text=True, timeout=540)
        if result.returncode not in {0, 2} or not result_path.is_file():
            raise ValueError(f"Lychee could not run the checks (exit status {result.returncode})")
        return json.loads(result_path.read_text(encoding="utf-8")), result.returncode


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("lychee", type=Path)
    args = cli.parse_args()
    try:
        urls = json.loads(args.manifest.read_text(encoding="utf-8"))["external_urls"]
        if not urls:
            raise ValueError("no external URLs in the manifest")
        report, status = run_lychee(args.lychee, urls)
        failures, challenges = assess(report, status)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        cli.exit(1, f"External link audit: {error}\n")

    references = {unquote(uri): locations for uri, locations in urls.items()}
    for url, message in sorted(challenges.items()):
        for place in references.get(unquote(url), [{"path": "external link", "line": 1}]):
            source = place["path"].replace("\r", "\\r").replace("\n", "\\n")
            print(f"External link {source}:{place['line']}: browser verification needed: {message} ({ascii(url)})")
    for url, message in sorted(failures):
        for place in references.get(unquote(url), [{"path": "external link", "line": 1}]):
            source = place["path"].replace("\r", "\\r").replace("\n", "\\n")
            print(f"External link {source}:{place['line']}: {ascii(message)} ({ascii(url)})", file=sys.stderr)
    print(f"Audited {len(urls)} external destinations: {len(failures)} failures, "
          f"{len(challenges)} access challenges, {report['excludes']} exclusions.")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
