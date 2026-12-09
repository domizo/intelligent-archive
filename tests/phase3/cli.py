"""Exercise the shipped CLI on synthetic files, including real local vectors when available."""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path


def check(cli, root):
    def run(*args, success=True):
        process = subprocess.run([cli, *map(str, args)], capture_output=True, timeout=60)
        if success and process.returncode:
            raise RuntimeError(process.stderr.decode())
        return process

    def obj(*args):
        return json.loads(run(*args, "--json").stdout)

    def search(archive, query, mode, *args):
        response = obj("search", archive, query, "--mode", mode, *args)
        assert response["schema_version"] == 1
        return response

    source = root / "source"
    (source / "docs").mkdir(parents=True)
    texts = {
        "docs/stars.md": "# Stars\nAstronomy studies a distant galaxy and its bright stars.\n",
        "docs/animals.txt": "A dog is a friendly domestic pet, closely related to the wolf.\n",
        "docs/train.txt": "A railway locomotive carries passengers by train along the track.\n",
        "docs/garden.txt": "The tree grows in the garden among flowers and leaves.\n",
        "docs/宇宙.json": '{"観測":"春の銀河観測。電波望遠鏡で記録した。"}\n',
        "docs/demo.rs": 'fn main() { println!("the telescope is ready"); }\n',
        "excluded.txt": "Excluded content unique privatephrase\n",
    }
    for name, content in texts.items():
        (source / name).write_text(content)
    (source / "docs/unavailable.pdf").write_bytes(b"%PDF synthetic unsupported fixture")
    basic = root / "basic.aiarc"
    output = root / "index.aiarc"
    obj("pack", source, "--output", basic)
    missing = search(basic, "stars", "auto")
    assert missing["route"] == ["metadata"] and not missing["results"][0]["is_derived"]
    initial = basic.read_bytes()
    model = next(m for m in obj("models")["models"] if m["id"] == "apple-word-en")
    options = ["--model", model["id"]] if model["available"] else []
    result = obj("index", basic, "--include", "docs", "--summaries", "--output", output, *options)
    coverage = result["coverage"]
    assert coverage["total_files"] == 8 and coverage["indexed"] == 6
    assert coverage["excluded"] == coverage["unsupported"] == 1
    assert basic.read_bytes() == initial and obj("inspect", output)["profile"] == "Intelligence"
    assert obj("verify", output, "--full")["verified"] == "full"
    first = output.read_bytes()
    assert run("index", basic, "--all", "--output", output, success=False).returncode != 0
    assert first == output.read_bytes()
    assert run("index", basic, "--output", root / "missing-opt-in.aiarc", success=False).returncode != 0
    assert not (root / "missing-opt-in.aiarc").exists()
    queries = [("galaxy", "fulltext", "docs/stars.md"), ("銀河観測", "fulltext", "docs/宇宙.json"),
               ("銀河", "fulltext", "docs/宇宙.json"), ("telescope", "literal", "docs/demo.rs")]
    routes = {}
    for query, mode, name in queries:
        answer = search(output, query, mode, "--prefix", "docs", "--top-k", "2")
        hit = answer["results"][0]
        assert hit["is_derived"] and hit["path"] == name and hit["segment_id"] and hit["extractor"]
        locator = hit["locator"]
        raw = run("read", output, "--path", name, "--offset", locator["start"],
                  "--length", locator["end"] - locator["start"]).stdout
        assert raw == hit["text"].encode() == (source / name).read_bytes()[locator["start"]:locator["end"]]
        routes[query] = answer["route"]
    assert not search(output, "privatephrase", "fulltext")["results"]
    assert search(output, "excluded", "metadata")["results"][0]["path"] == "excluded.txt"
    unsupported = run("search", output, "galaxy", "--mode", "semantic", "--json", success=False)
    assert unsupported.returncode == 4 and not unsupported.stdout
    fallback = search(output, "galaxy", "semantic", "--allow-fallback")
    assert fallback["results"][0]["path"] == "docs/stars.md" and "semantic_unavailable" in fallback["missing"]
    semantic = {}
    if model["available"]:
        assert coverage["vector_rows"] > 0
        for mode in ("semantic", "hybrid"):
            hits = search(output, "puppy", mode, "--model", model["id"], "--top-k", "2")
            hit = hits["results"][0]
            assert hit["path"] == "docs/animals.txt" and "puppy" not in hit["text"].lower()
            assert hit["model"] == model["model"] and hit["is_derived"]
            semantic[mode] = {"path": hit["path"], "route": hits["route"]}
    restore = root / "restored"
    obj("extract", output, "--output", restore)
    restored = sorted(p.relative_to(restore) for p in restore.rglob("*") if p.is_file())
    originals = sorted(p.relative_to(source) for p in source.rglob("*") if p.is_file())
    assert restored == originals and all((restore / n).read_bytes() == (source / n).read_bytes() for n in originals)
    return {"coverage": coverage, "routes": routes, "model": model, "semantic": semantic,
            "fallback": fallback["route"], "byte_identical_restored_files": len(restored),
            "archives": {"basic_bytes": len(initial), "intelligence_bytes": len(first)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        results = check(args.cli.resolve(), Path(temp).resolve())
    report = json.dumps(results, ensure_ascii=False, indent=2)
    print(report)
    if args.output:
        args.output.write_text(report + "\n")


if __name__ == "__main__":
    main()
