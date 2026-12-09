"""Query public PyPI release metadata for the exact wheels in the P0 environment."""

import argparse
import importlib.metadata as metadata
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

NAMES = (
    "apsw",
    "blake3",
    "fastcdc",
    "zstandard",
    "click",
    "click-default-group",
    "codetiming",
    "humanize",
    "py-cpuinfo",
    "typing-extensions",
)


def scan():
    rows = []
    for name in NAMES:
        info = metadata.metadata(name)
        version = info["Version"]
        url = f"https://pypi.org/pypi/{name}/{version}/json"
        with urllib.request.urlopen(url, timeout=20) as response:
            payload = json.load(response)
        licenses = (
            [info.get("License-Expression") or info.get("License")]
            if info.get("License-Expression") or info.get("License")
            else [
                v for v in info.get_all("Classifier", []) if v.startswith("License ::")
            ]
        )
        rows.append(
            dict(
                package=name,
                version=version,
                url=url,
                licenses=licenses,
                published_advisories=[
                    v["id"]
                    for v in payload["vulnerabilities"]
                    if v.get("withdrawn") is None
                ],
            )
        )
    return dict(as_of_utc=datetime.now(timezone.utc).isoformat(), releases=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(scan(), indent=2) + "\n")
