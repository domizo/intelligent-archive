"""Seeded MCP selector, cursor, argument and byte-range checks on untouched golden archives."""
import argparse
import base64
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "crates/aiarc-mcp/tests"))
from stdio import client


def check(binary):
    rng = random.Random(20261209)
    expected = b"hello\n"
    fixtures = [ROOT / "fixtures" / f for f in ("basic-0.1.aiarc", "preview-1.aiarc")]
    with client(binary, fixtures) as rpc:
        archives = rpc.call("list_archives", {})["archives"]
        ids = {a["display_name"]: {"archive_id": a["archive_id"]} for a in archives}
        basic, other = (ids[f.name] for f in fixtures)
        cursor = rpc.call("list_files", dict(basic, limit=1))["next_cursor"]
        for _ in range(64):
            offset = rng.choice([rng.randrange(10), 2**64 - 1, -1])
            length = rng.choice([rng.randrange(8), 262145, 2**64 - 1])
            valid = 0 <= offset <= len(expected) and length <= len(expected) - offset
            out = rpc.call("read_range", dict(basic, path="docs/a.txt", offset=offset, length=length), reject=not valid)
            if valid:
                assert base64.b64decode(out["data"]) == expected[offset:offset + length]
                assert not out["integrity"]["file_verified"]
            pos = rng.randrange(len(cursor))
            forged = cursor[:pos] + ("B" if cursor[pos] == "A" else "A") + cursor[pos+1:]
            rpc.call("list_files", dict(basic, cursor=forged), reject=True)
            rpc.call("search", dict(basic, mode="metadata", query="hello",
                                    **{"extra" + str(rng.randrange(1 << 30)): rng.randrange(100)}), reject=True)
        rpc.call("list_files", dict(other, cursor=cursor), reject=True)
        rpc.call("list_files", dict(basic, prefix="docs", cursor=cursor), reject=True)
        page = rpc.call("list_files", dict(basic, cursor=cursor))
        assert page["entries"][0]["path"] == "docs/a.txt"
    return {"seed": 20261209, "range_cases": 64, "mutated_cursor_cases": 64,
            "unknown_argument_cases": 64, "cross_scope_rejections": 2}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    print(json.dumps(check(parser.parse_args().binary.resolve(strict=True))))
