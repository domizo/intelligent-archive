"""Verify the local Lance exchange against synthetic originals and native AIARC."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
from time import perf_counter
import zlib

import lance
import pyarrow as pa


ROOT = Path(__file__).resolve().parents[2]
ADAPTER = ROOT / "experiments/lance/exchange.py"
MODEL = "apple-word-en"
IMAGE_PNG = "images/checker.png"
IMAGE_JPEG = "images/地図.jpg"
ENGLISH = "texts/animals.txt"
JAPANESE = "texts/星空.md"
EMPTY = "texts/empty.txt"
IGNORED = "00-unsupported.bin"


def png():
    """Create a tiny truecolor image from six synthetic pixels."""
    def chunk(name, value):
        return struct.pack(">I", len(value)) + name + value + struct.pack(">I", zlib.crc32(name + value))

    pixels = (
        b"\x00" + bytes((244, 52, 47, 33, 174, 92, 50, 113, 230))
        + b"\x00" + bytes((19, 29, 42, 241, 210, 76, 232, 241, 249))
    )
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 3, 2, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def prepare(source):
    (source / "texts").mkdir(parents=True)
    (source / "images").mkdir()
    # Enough bytes to exercise a second, nonzero original locator.
    english = "A dog is a friendly domestic pet. A puppy plays with an animal in the garden.\n"
    japanese = "春の銀河観測を記録した。電波望遠鏡で星空を観測し、画像を比較した。\n"
    data = {
        IGNORED: bytes(range(16)),
        IMAGE_PNG: png(),
        ENGLISH: (english * 34).encode(),
        JAPANESE: ("# 観測ノート\n" + japanese * 32).encode(),
        EMPTY: b"",
    }
    for path, raw in data.items():
        (source / path).write_bytes(raw)
    subprocess.run(
        ["/usr/bin/sips", "-s", "format", "jpeg", source / IMAGE_PNG, "--out", source / IMAGE_JPEG],
        check=True, capture_output=True, timeout=20,
    )
    data[IMAGE_JPEG] = (source / IMAGE_JPEG).read_bytes()
    assert data[IMAGE_JPEG].startswith(b"\xff\xd8") and data[IMAGE_JPEG].endswith(b"\xff\xd9")
    for path in sorted(source.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        path.chmod(0o755 if path.is_dir() else 0o644)
        os.utime(path, (1700000000, 1700000000))
    return data


def run(*args, check=True):
    proc = subprocess.run(args, check=False, capture_output=True, timeout=90)
    if check and proc.returncode:
        raise RuntimeError(proc.stderr.decode(errors="replace"))
    return proc


def digest(data):
    return sha256(data).hexdigest()


def f32_le(values):
    return struct.pack(f"<{len(values)}f", *values)


def context_rows(ctx):
    paths = {}
    vectors = {row["segment_id"]: row["values"] for row in ctx["vectors"]}
    for segment in ctx["segments"]:
        spot = segment["locator"]
        key = (segment["path"], spot["start"], spot["end"])
        assert key not in paths
        paths[key] = {
            "file_id": segment["file_id"],
            "digest": segment["source_digest"],
            "extractor": segment["extractor"],
            "text": segment["text"],
            "vector": f32_le(vectors[segment["segment_id"]]) if segment["segment_id"] in vectors else None,
        }
    return paths


def changed_bundle(bundle, destination, name, field, alter):
    """Write a fresh schema-valid Lance table with a different value in its first row."""
    destination.mkdir()
    for child in bundle.iterdir():
        if child.name == name:
            table = lance.dataset(str(child)).to_table()
            rows = table.to_pylist()
            rows[0][field] = alter(rows[0][field])
            table = pa.Table.from_pylist(rows, schema=table.schema)
            lance.write_dataset(table, str(destination / name), mode="create", data_storage_version="2.1")
        elif child.is_dir():
            shutil.copytree(child, destination / child.name)
        else:
            shutil.copyfile(child, destination / child.name)


def check(aiarc, context, work):
    def cli(*args):
        return json.loads(run(aiarc, *args, "--json").stdout)

    adapter = [sys.executable, ADAPTER, "--aiarc", aiarc, "--context", context]
    passed = []
    originals = prepare(work / "source")
    selected = {path: data for path, data in originals.items() if path != IGNORED}
    models = cli("models")["models"]
    installed = next(record["model"] for record in models if record["id"] == MODEL and record["available"])
    basic = work / "source-basic.aiarc"
    source = work / "source.aiarc"
    bundle = work / "dataset"
    imported = work / "imported.aiarc"
    cli("pack", work / "source", "--output", basic)
    source_index = cli("index", basic, "--all", "--model", MODEL, "--output", source)
    assert source_index["coverage"]["vector_rows"] > 0
    assert cli("verify", source, "--full")["verified"] == "full"
    before = digest(source.read_bytes())
    source_context = json.loads(run(context, "export", source).stdout)
    assert source_context["model"] == installed and source_context["vectors"]
    passed.append("macOSのローカルEmbeddingと合成原本で元アーカイブを構成")

    clock = perf_counter()
    run(*adapter, "export", source, bundle)
    export_ms = (perf_counter() - clock) * 1000
    original_table = lance.dataset(str(bundle / "originals.lance")).to_table()
    segment_table = lance.dataset(str(bundle / "segments.lance")).to_table()
    vector_table = lance.dataset(str(bundle / "embeddings.lance")).to_table()
    schema = original_table.schema
    assert schema.field("file_id").type == pa.uint64()
    assert schema.field("source_digest").type == pa.binary(32)
    assert schema.field("payload").type == pa.large_binary()
    assert schema.field("start").type == schema.field("end").type == pa.uint64()
    vector_type = vector_table.schema.field("values").type
    assert pa.types.is_fixed_size_list(vector_type)
    assert vector_type.value_type == pa.float32() and vector_type.list_size == installed["dimension"]
    assert original_table.num_rows == len(selected)
    assert segment_table.num_rows == len(source_context["segments"])
    assert vector_table.num_rows == len(source_context["vectors"])
    passed.append("独立したLance SDKで列型・行数・Embedding次元を照合")

    source_list = {row["path"]: row for row in cli("list", source)["entries"] if row["kind"] == "file"}
    file_rows = {}
    mime = {IMAGE_PNG: "image/png", IMAGE_JPEG: "image/jpeg"}
    for row in original_table.to_pylist():
        path = row["path"]
        assert path in selected and row["file_id"] not in file_rows
        assert row["payload"] == selected[path] == run(aiarc, "read", source, "--path", path).stdout
        assert row["start"] == 0 and row["end"] == len(selected[path])
        assert row["source_digest"].hex() == source_list[path]["content_digest"]
        assert row["file_id"] == source_list[path]["id"]
        if path in mime:
            assert row["mime_type"] == mime[path]
        file_rows[row["file_id"]] = path
    assert set(file_rows.values()) == set(selected)
    passed.append("PNG・JPEG・英日UTF-8・0 Bテキストと全原本locatorがバイト一致")

    source_segments = {row["segment_id"]: row for row in source_context["segments"]}
    for row in segment_table.to_pylist():
        original = source_segments[row["segment_id"]]
        start, end = row["start"], row["end"]
        expected = original["locator"]
        assert expected == {"type": "byte_range", "start": start, "end": end}
        assert row["text"] == original["text"] and row["file_id"] == original["file_id"]
        assert row["extractor_id"] == original["extractor"]["id"]
        assert row["extractor_version"] == original["extractor"]["version"]
        assert row["text"].encode() == selected[file_rows[row["file_id"]]][start:end]
    assert any(row["start"] > 0 for row in segment_table.to_pylist())
    assert {file_rows[row["file_id"]] for row in segment_table.to_pylist()} >= {ENGLISH, JAPANESE}
    passed.append("日英テキストのセグメント・非ゼロ開始位置・抽出器が一致")

    source_vectors = {row["segment_id"]: f32_le(row["values"]) for row in source_context["vectors"]}
    assert {row["segment_id"]: f32_le(row["values"]) for row in vector_table.to_pylist()} == source_vectors
    passed.append("Lanceのfloat32 Embeddingがバイト単位で一致")

    # Move the source away before importing to verify that the bundle is self-contained.
    independent_source = work / "source-for-reference.aiarc"
    source.rename(independent_source)
    clock = perf_counter()
    run(*adapter, "import", bundle, imported)
    import_ms = (perf_counter() - clock) * 1000
    assert not source.exists() and digest(independent_source.read_bytes()) == before
    assert cli("verify", imported, "--full")["verified"] == "full"
    imported_list = {row["path"]: row for row in cli("list", imported)["entries"] if row["kind"] == "file"}
    assert set(imported_list) == set(selected)
    for path, raw in selected.items():
        assert run(aiarc, "read", imported, "--path", path).stdout == raw
        assert imported_list[path]["content_digest"] == source_list[path]["content_digest"]
    assert any(source_list[path]["id"] != imported_list[path]["id"] for path in selected)
    passed.append("元アーカイブを移動した状態で新規アーカイブへ復元し全件検証")

    imported_context = json.loads(run(context, "export", imported).stdout)
    assert imported_context["model"] == source_context["model"]
    old_context, new_context = context_rows(source_context), context_rows(imported_context)
    assert old_context.keys() == new_context.keys() and any(old_context[k] != new_context[k] for k in old_context)
    for (path, start, end), observed in new_context.items():
        old = old_context[path, start, end]
        assert observed["file_id"] == imported_list[path]["id"]
        assert {k: v for k, v in observed.items() if k != "file_id"} == {
            k: v for k, v in old.items() if k != "file_id"
        }
        original_slice = run(aiarc, "read", imported, "--path", path, "--offset", str(start),
                             "--length", str(end - start)).stdout
        assert original_slice == observed["text"].encode()
    passed.append("再割り当てしたファイルIDでlocatorとEmbeddingを復元原本に再照合")

    queries = []
    for query, mode, path in (("dog", "fulltext", ENGLISH), ("銀河観測", "fulltext", JAPANESE),
                              ("puppy", "semantic", ENGLISH)):
        opts = ("--model", MODEL) if mode == "semantic" else ()
        first = cli("search", independent_source, query, "--mode", mode, *opts)
        second = cli("search", imported, query, "--mode", mode, *opts)
        assert first["route"] == second["route"]
        assert first["results"][0]["path"] == second["results"][0]["path"] == path
        queries.append(dict(query=query, route=second["route"], path=path))
    passed.append("取込後の英日全文検索とローカル意味検索が元と一致")

    digest_error = "original BLAKE3 digest differs"
    segment_error = "segment locator or UTF-8 original bytes differ"
    cases = {
        "digest": ("originals.lance", "source_digest", lambda val: bytes([val[0] ^ 1]) + val[1:], digest_error),
        "payload": ("originals.lance", "payload", lambda val: val[:-1] + bytes([val[-1] ^ 1]), digest_error),
        "original-locator": ("originals.lance", "start", lambda val: val + 1, "locator"),
        "locator": ("segments.lance", "end", lambda val: val + 1, segment_error),
        "text": ("segments.lance", "text", lambda val: ("X" if val[:1] != "X" else "Y") + val[1:], segment_error),
        "vector": ("embeddings.lance", "values", lambda val: [0.0] * len(val), "vector normalization"),
        "path": ("originals.lance", "path", lambda _: "photos/../invalid.png", "unsafe archive path"),
    }
    rejected = []
    for label, (table, field, alter, expected) in cases.items():
        tampered = work / f"changed-{label}"
        invalid = work / f"invalid-{label}.aiarc"
        changed_bundle(bundle, tampered, table, field, alter)
        prior_names = set(work.iterdir())
        result = run(*adapter, "import", tampered, invalid, check=False)
        assert result.returncode and not invalid.exists() and set(work.iterdir()) == prior_names
        message = result.stderr.decode().strip()
        assert expected in message, (label, message)
        rejected.append(dict(case=label, exit_code=result.returncode, message=message))
    passed.append("変更された原本digest・原本バイト・位置・抽出テキスト・ベクトルと不正パスを拒否")

    imported_hash = digest(imported.read_bytes())
    existing_import = run(*adapter, "import", bundle, imported, check=False)
    existing_export = run(*adapter, "export", independent_source, bundle, check=False)
    assert existing_import.returncode and existing_export.returncode
    assert digest(imported.read_bytes()) == imported_hash and digest(independent_source.read_bytes()) == before
    assert lance.dataset(str(bundle / "originals.lance")).to_table().equals(original_table)
    passed.append("既存の入力アーカイブ・出力アーカイブ・Lanceテーブルを保全")

    race_output = work / "racing-publication"
    prior_names = set(work.iterdir())
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(run, *adapter, "export", independent_source, race_output, check=False)
                for _ in range(2)]
        publish_codes = sorted(job.result().returncode for job in jobs)
    assert publish_codes[0] == 0 and publish_codes[1] > 0
    assert set(work.iterdir()) == prior_names | {race_output}
    assert lance.dataset(str(race_output / "originals.lance")).to_table().equals(original_table)
    passed.append("同時エクスポートは1件のみ公開し、勝者のテーブルと作業フォルダーを確認")

    reports = {
        "source-context.json": source_context,
        "imported-context.json": imported_context,
        "schemas.json": {name: str(table.schema) for name, table in (
            ("originals", original_table), ("segments", segment_table), ("embeddings", vector_table),
        )},
    }
    for name, data in reports.items():
        (work / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "passed": passed, "rejected": rejected, "platform": platform.platform(),
        "concurrent_export_exit_codes": publish_codes,
        "python": platform.python_version(), "pylance": lance.__version__, "pyarrow": pa.__version__,
        "model": installed, "queries": queries,
        "rows": {"originals": original_table.num_rows, "segments": segment_table.num_rows,
                 "embeddings": vector_table.num_rows},
        "embedding_f32_bytes_matched": sum(map(len, source_vectors.values())),
        "originals": {path: {"bytes": len(data), "sha256": digest(data),
                             "source_digest": source_list[path]["content_digest"],
                             "source_id": source_list[path]["id"], "imported_id": imported_list[path]["id"]}
                      for path, data in selected.items()},
        "archives": {"source": {"bytes": independent_source.stat().st_size, "sha256": before},
                     "imported": {"bytes": imported.stat().st_size, "sha256": imported_hash}},
        "local_timings_ms": {"export": round(export_ms, 2), "import": round(import_ms, 2)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("aiarc", type=Path)
    parser.add_argument("context", type=Path)
    parser.add_argument("--workdir", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("validation assertions must be enabled")
    work = args.workdir.resolve()
    work.mkdir(parents=True, exist_ok=False)
    report = check(args.aiarc.resolve(), args.context.resolve(), work)
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    (work / "report.json").write_text(encoded, encoding="utf-8")
    print(encoded, end="")


if __name__ == "__main__":
    main()
