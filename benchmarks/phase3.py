"""Local Phase 3 benchmark using the real release SearchIndex and Apple English word model."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import sqlite3
import statistics
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
SEED = 310031
K = 10
WORDS = """
river ocean bay forest field coast island mountain lake garden desert beach
whale dolphin bird fish deer wolf bear sheep crab horse otter shark rabbit
small large ancient green quiet blue silver golden wild white brown bright
growth shelter winter summer water wind storm frost cloud grain soil moss
restore measure describe inspect compare observe protect explore record track
patient team scholar worker sailor teacher pilot diver engineer farmer artist
""".split()
JAPANESE = (
    "海辺の研究班が天体観測と水質検査を同じ夜に行った。",
    "高原の天文台で天体観測。星空の明るさを記録した。",
    "気温の変化を夜間測量で調べ、観測地点を記録した。",
    "海鳥の生態調査では、朝の観測と試料の採取を行う。",
    "干潟に残る足跡をもとに、過去の生態系を復元した。",
    "草地から眺める星空観測会で、参加者が天体を撮影した。",
)
JA_QUERIES = ("天体観測", "観測", "夜間測量", "空観測", "試料", "生態系")


def ms(start):
    return (time.perf_counter_ns() - start) / 1e6


def generate(root):
    rng = random.Random(SEED)
    source = root / "source"
    source.mkdir()
    japanese = []
    digest = sha256()
    total = 0
    for i in range(576):
        if i < 384:
            words = rng.sample(WORDS, 12)
            marker = "migration" if i % 4 == 0 else "weather"
            text = f"{marker} report\n" + " ".join(words) + ".\n"
            leaf = f"report-{i:04}.md"
        else:
            text = f"調査{i}。{JAPANESE[i % len(JAPANESE)]}\n"
            japanese.append(text)
            leaf = f"野帳-{i:04}.txt"
        raw = text.encode()
        total += len(raw)
        digest.update(leaf.encode() + b"\0" + raw + b"\0")
        path = source / leaf
        path.write_bytes(raw)
        path.chmod(0o644)
        os.utime(path, (1700000000, 1700000000))
    holdout = [" ".join(rng.sample(WORDS, 4)) for _ in range(48)]
    query_path = root / "held-out.txt"
    query_path.write_text("\n".join(holdout) + "\n", encoding="utf-8")
    return (source, query_path, japanese,
            {"seed": SEED, "file_count": 576, "input_bytes": total, "path_content_sha256": digest.hexdigest()})


def tokenizer_benchmark(root, docs):
    swift = root / "tokenizer"
    subprocess.run(["xcrun", "swiftc", "-O", "-module-cache-path", str(root / "swift-cache"),
                    str(ROOT / "benchmarks/phase3_tokenize.swift"), "-o", str(swift)], check=True)
    raw = json.dumps([*docs, *JA_QUERIES]).encode()
    tokenized = json.loads(subprocess.check_output([swift], input=raw))
    results = {}
    for name in ("trigram", "nl-word+unicode61"):
        tab = sqlite3.connect(":memory:")
        tokenizer = "trigram" if name == "trigram" else "unicode61"
        terms = docs if name == "trigram" else tokenized["tokens"][:len(docs)]
        needles = JA_QUERIES if name == "trigram" else tokenized["tokens"][len(docs):]
        start = time.perf_counter_ns()
        tab.execute(f"CREATE VIRTUAL TABLE doc USING fts5(body,content='',tokenize='{tokenizer}')")
        tab.executemany("INSERT INTO doc(rowid,body) VALUES(?,?)", enumerate(terms, start=1))
        tab.commit()
        build_ms = ms(start)
        rows = {}
        for query, terms in zip(JA_QUERIES, needles):
            expected = {i for i, doc in enumerate(docs, start=1) if query in doc}
            match = '"' + terms.replace('"', '""') + '"'
            trials = []
            for _ in range(10):
                start = time.perf_counter_ns()
                matches = {row[0] for row in tab.execute("SELECT rowid FROM doc WHERE doc MATCH ?", (match,))}
                trials.append(ms(start))
            rows[query] = {"expected": len(expected), "hits": len(matches),
                           "tp": len(matches & expected), "query_median_ms": statistics.median(trials[1:])}
        results[name] = {"build_ms": build_ms, "db_bytes": len(tab.serialize()), "queries": rows}
        tab.close()
    return {"sqlite_version": sqlite3.sqlite_version, "documents": len(docs),
            "apple_tokenization_batch_ms_including_queries": tokenized["ms"], "methods": results}


def recall(gold, found):
    return statistics.mean(len(set(a) & set(b)) / K for a, b in zip(gold, found))


def vector_benchmark(root, product):
    import numpy as np
    import usearch
    from usearch.index import Index

    d = product["model"]["dimension"]
    corpus = np.fromfile(root / "vectors.f32le", dtype="<f4").reshape(-1, d)
    queries = np.fromfile(root / "queries.f32le", dtype="<f4").reshape(-1, d)
    assert len(corpus) == product["coverage"]["vector_rows"] and len(queries) == 48
    ids = np.arange(len(corpus), dtype=np.uint64)
    # Same normalized Float32 query in all methods. Ties resolve by document order.
    def top(scores):
        return np.lexsort((ids, -scores))[:K]

    gold = [top(corpus @ q) for q in queries]
    comparisons = {}
    for name in ("exact-f32", "exact-f16", "exact-i8", "usearch-hnsw-f32"):
        start = time.perf_counter_ns()
        if name == "exact-f32":
            storage = corpus.copy()
            size = storage.nbytes
            search = lambda q: top(storage @ q)
        elif name == "exact-f16":
            storage = corpus.astype("<f2")
            size = storage.nbytes
            search = lambda q: top(storage @ q)
        elif name == "exact-i8":
            scale = np.max(np.abs(corpus), axis=1) / np.float32(127)
            storage = np.rint(corpus / scale[:, None]).astype(np.int8)
            size = storage.nbytes + scale.nbytes
            search = lambda q: top((storage @ q) * scale)
        else:
            index = Index(ndim=d, metric="cos", dtype="f32", connectivity=16,
                          expansion_add=64, expansion_search=32)
            index.add(ids, corpus, threads=1)
            search = lambda q: index.search(q, K, threads=1).keys
        build_ms = ms(start)
        if name == "usearch-hnsw-f32":
            path = root / "hnsw.usearch"
            index.save(str(path))
            size = path.stat().st_size
        for q in queries:
            search(q)
        times = []
        for _ in range(5):
            found = []
            for q in queries:
                start = time.perf_counter_ns()
                result = search(q)
                times.append(ms(start))
                found.append(result)
        comparisons[name] = {"recall_at_10": recall(gold, found), "bytes": size,
                             "build_ms": build_ms, "warm_query_median_ms": statistics.median(times)}
    return {"numpy": np.__version__, "usearch": usearch.__version__, "dimension": d,
            "corpus_vectors": len(corpus), "queries": len(queries), "k": K,
            "hnsw": {"connectivity": 16, "expansion_add": 64, "expansion_search": 32},
            "results": comparisons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for synthetic inputs and outputs")
    parser.add_argument("--probe", type=Path, default=ROOT / "target/release/examples/phase3_probe")
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    source, queries, docs, corpus = generate(root)
    products = root / "products"
    products.mkdir()
    subprocess.run([args.probe.resolve(), source, products, queries], check=True)
    product = json.loads((products / "product.json").read_text())
    results = {"corpus": corpus, "platform": platform.platform(),
               "profile_trials": 3, "warm_query_trials": 9, "requested_top_k": K,
               "product": product, "tokenizers": tokenizer_benchmark(root, docs),
               "vector_comparison": vector_benchmark(products, product)}
    out = root / "results.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
