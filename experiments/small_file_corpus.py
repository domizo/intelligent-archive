"""Reproducible, synthetic measured and training inputs for Phase 5 §12.3."""

import argparse
from collections.abc import Iterator
from dataclasses import dataclass
import json
import os
from pathlib import Path
import random
import tempfile

from experiments.corpus import MTIME, generate


@dataclass(frozen=True)
class Dataset:
    name: str
    files: dict[str, bytes]
    training: list[bytes]


def b01() -> Dataset:
    # Read the exact B01 input used in earlier measurements from its sole generator.
    with tempfile.TemporaryDirectory(prefix="aiarc-b01-") as scratch:
        source = Path(scratch) / "source"
        generate(source)
        root = source / "B01"
        files = {path.relative_to(root).as_posix(): path.read_bytes()
                 for path in sorted(root.rglob("*")) if path.is_file()}

    # Preserve B01's source shape and repeat schedule, with distinct module IDs.
    training = [(f"def transform_{i}(value):\n    return value + {i}\n" * (1 + i % 11)).encode()
                for i in range(256, 1280)]
    return Dataset("B01", files, training)


def event_json(number: int, rng: random.Random) -> bytes:
    event = {
        "type": "queue.job.completed",
        "schema": "sample.telemetry.v1",
        "correlation_id": f"job-{number:06d}-{rng.getrandbits(64):016x}",
        "executor": {"pool": f"batch-{number % 7}", "attempt": 1 + number % 3},
        "stages": [{"name": name, "duration_ms": rng.randrange(8, 480),
                    "records_processed": rng.randrange(50, 12500)}
                   for name in ("queue", "load", "transform", "persist", "commit")],
        "result": {"status": "completed", "retained": True, "reason": None},
    }
    return (json.dumps(event, indent=2) + "\n").encode()


def source_python(number: int, rng: random.Random) -> bytes:
    fields = ("asset", "origin", "caption", "owner", "collection", "description")
    checks = "".join(f"    {key} = normalize_text(record.get({key!r}, ''))\n"
                     for key in fields[:3 + (number % 4)])
    return (
        "from collections.abc import Mapping\n"
        "\n"
        "def normalize_text(value: object) -> str:\n"
        "    return ' '.join(str(value).strip().split())\n"
        "\n"
        f"def read_record_{number:06d}(record: Mapping[str, object]) -> dict[str, object]:\n"
        f"    \"\"\"Read one manifest record from partition {number % 41}.\"\"\"\n"
        f"    row_id = record.get('id', {rng.randrange(100_000, 900_000)})\n"
        "    if isinstance(row_id, bool) or not row_id:\n"
        "        raise ValueError('record ID is required')\n"
        f"{checks}"
        "    return {'id': row_id, 'origin': origin, 'caption': caption, 'asset': asset}\n"
    ).encode()


def config_toml(number: int, rng: random.Random) -> bytes:
    return (
        "# Local batch processing policy, schema version 1.\n"
        "[pipeline]\n"
        f'name = "catalog-{number:06d}"\n'
        'format = "utf8-json"\n'
        'stages = ["discover", "normalize", "index", "commit"]\n'
        f'partition = "batch-{number % 37:02d}"\n'
        'source = "./synthetic/input"\n'
        'destination = "./synthetic/output"\n'
        "\n[limits]\n"
        f"timeout_ms = {rng.randrange(5000, 45000)}\n"
        f"queue_capacity = {rng.randrange(20, 600)}\n"
        'allowed_shards = ["north", "south", "west"]\n'
        "\n[logging]\n"
        'level = "info"\n'
        'include = ["correlation_id", "job_id", "result"]\n'
    ).encode()


def note_text(number: int, rng: random.Random) -> bytes:
    checks = ("入力件数と処理件数を照合する。", "メタデータの表記揺れを確認する。",
              "差分の理由を担当者へ共有する。", "再検証の結果を記録へ添付する。")
    steps = "\n".join(f"{i + 1}. {text}" for i, text in enumerate(checks[:2 + number % 3]))
    return (
        f"作業記録 {number:06d} / Synthetic handoff note\n"
        "作業対象は、ローカルで再生成できる架空のファイルです。\n"
        "\n"
        "確認項目\n"
        f"{steps}\n"
        "\n"
        f"参照番号: {rng.randrange(1_000_000, 9_000_000)}\n"
        "Next review: check the generated records against the fixture manifest.\n"
        "Keep the sample and the log together for the next review.\n"
    ).encode()


def noise_blob(_number: int, rng: random.Random) -> bytes:
    return rng.randbytes(rng.randrange(384, 1025))


FAMILIES = (("json", event_json), ("py", source_python), ("toml", config_toml),
            ("txt", note_text), ("bin", noise_blob))


def mixed_samples(batches: int, starting_id: int, seed: int) -> Iterator[tuple[str, bytes]]:
    rng = random.Random(seed)
    for batch in range(batches):
        number = (starting_id + batch) * len(FAMILIES)
        for offset, (extension, make_file) in enumerate(FAMILIES):
            sample = number + offset
            yield f"items/{sample:06d}.{extension}", make_file(sample, rng)


def mixed() -> Dataset:
    # Number-first sorting interleaves five families. Duplicate nonempty files
    # are added in later path order to exercise reuse beyond a nearby block.
    files = dict(mixed_samples(448, starting_id=0, seed=629117))
    unique_paths = tuple(files)
    for number in range(20):
        copied = unique_paths[number * 89]
        extension = copied.rsplit(".", 1)[1]
        files[f"items/900000-dupe-{number:02d}.{extension}"] = files[copied]
    for number in range(10):
        files[f"items/999999-empty-{number:02d}.txt"] = b""

    # Same families and distributions, independently generated IDs and entropy.
    training = [data for _, data in mixed_samples(256, starting_id=4000, seed=702821)]
    return Dataset("MIXED", files, training)


def datasets() -> Iterator[Dataset]:
    for build in (b01, mixed):
        dataset = build()
        if set(dataset.files.values()).intersection(dataset.training):
            raise ValueError(f"{dataset.name} training data overlap measured content")
        yield dataset


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="new directory for measured input files")
    root = parser.parse_args().root
    root.mkdir()
    for dataset in datasets():
        tree = root / dataset.name
        for name, content in dataset.files.items():
            path = tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as file:
                file.write(content)
        for path in [*tree.rglob("*"), tree]:
            os.utime(path, (MTIME, MTIME))


if __name__ == "__main__":
    main()
