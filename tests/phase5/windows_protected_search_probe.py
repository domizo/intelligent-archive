"""Verify a Mac-authored protected search fixture on the designated fixed NTFS host."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import runpy
import subprocess
import sys
import tempfile


JOB = "phase5-protected-search-native"
SEALED = "macos.sealed.aiarc"
DAMAGED = "macos.damaged-index.aiarc"
REFERENCE = "macos-reference.json"
CLI = "aiarc.exe"
ENVIRONMENT_PROBE = "phase3_probe.py"
LANGUAGES = {"english": ("galaxy", "fts5_unicode61"), "japanese": ("銀河観測", "fts5_trigram")}
# Existing public interoperability test vector. These are never user credentials.
VECTOR_LINE = "Public vector · テスト\n".encode("utf-8")
WRONG_LINE = b"wrong synthetic passphrase\n"
HEADER_BYTES, BLOCK_BYTES, TAG_BYTES = 96, 262144, 16
AUTH_ERROR = "invalid archive: encrypted block authentication failed"


def digest(data):
    return sha256(data).hexdigest()


def check_manifest_files(kit, manifest):
    files = manifest["files"]
    assert {SEALED, DAMAGED, REFERENCE, CLI, ENVIRONMENT_PROBE, Path(__file__).name} <= files.keys()
    for name, expected in files.items():
        path = PurePosixPath(name)
        assert (not path.is_absolute() and path.parts and path.as_posix() == name
                and ".." not in path.parts and "\\" not in name and ":" not in name)
        member = kit.joinpath(*path.parts)
        assert member.resolve(strict=True).is_relative_to(kit), name
        assert digest(member.read_bytes()) == expected, name


def check_fixture(kit, reference):
    assert reference["schema_version"] == 1 and reference["queries"].keys() == LANGUAGES.keys()
    block = reference["tampered_block"]
    offset = reference["tampered_tag_offset"]
    assert type(block) is int and block > 0
    assert offset == HEADER_BYTES + block * (BLOCK_BYTES + TAG_BYTES) + BLOCK_BYTES
    assert reference["index_bytes"] >= BLOCK_BYTES
    source = (kit / SEALED).read_bytes()
    damaged = (kit / DAMAGED).read_bytes()
    assert len(source) == len(damaged) >= offset + TAG_BYTES
    assert source[:offset] == damaged[:offset] and source[offset + 1:] == damaged[offset + 1:]
    assert source[offset] ^ damaged[offset] == 1
    return {"index_bytes": reference["index_bytes"], "block": block, "tag_offset": offset}


def invoke(cli, work, environment, verb, archive, *options, password=VECTOR_LINE, exit_code=0):
    process = subprocess.run(
        [cli, "protect", verb, archive, *options, "--passphrase-stdin"],
        input=password, capture_output=True, cwd=work, env=environment, timeout=40,
    )
    if process.returncode != exit_code:
        raise RuntimeError(f"protect {verb} returned {process.returncode}, expected {exit_code}")
    if not exit_code:
        assert not process.stderr, verb
    return process


def write_output(results, name, data):
    with (results / name).open("xb") as output:
        output.write(data)


def verify(kit, work, results, reference, receipt):
    scratch = work / "scratch"
    scratch.mkdir()
    environment = dict(os.environ, TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch))
    cli, sealed, damaged = (kit / name for name in (CLI, SEALED, DAMAGED))

    def protected(verb, archive, *options, **controls):
        return invoke(cli, work, environment, verb, archive, *options, **controls)

    def search(archive, query, *options, **controls):
        return protected("search", archive, query, "--json", *options, **controls)

    receipt["queries"] = {}
    for language, (query, route) in LANGUAGES.items():
        expected = reference["queries"][language]
        assert expected["query"] == query
        result = search(sealed, query, "--mode", "fulltext").stdout
        answer = json.loads(result)
        assert answer == expected["expected"], language
        assert answer["mode"] == "fulltext" and answer["route"] == [route], language
        hit, = answer["results"]
        assert hit["is_derived"] and hit["locator"]["type"] == "byte_range", language
        receipt["checks"].append(f"{language}-fulltext")

        locator, path = hit["locator"], hit["path"]
        start, end = locator["start"], locator["end"]
        assert 0 <= start < end <= expected["original_bytes"], language
        original = protected("read", sealed, "--path", path).stdout
        assert (len(original), digest(original)) == (expected["original_bytes"], expected["original_sha256"])
        recovered = protected("read", sealed, "--path", path, "--offset", str(start),
                              "--length", str(end - start)).stdout
        assert recovered == original[start:end] == hit["text"].encode("utf-8"), language
        assert digest(recovered) == expected["locator_sha256"], language
        write_output(results, f"{language}.json", result)
        write_output(results, f"{language}-locator.bin", recovered)
        receipt["queries"][language] = {
            "route": answer["route"], "path": path, "locator": locator,
            "range_sha256": digest(recovered), "range_bytes": len(recovered),
            "original_sha256": digest(original), "original_bytes": len(original),
        }
    receipt["checks"].append("original-locators")

    receipt["rejected"] = {}
    rejections = (
        ("wrong-passphrase", sealed, ("--mode", "fulltext"), WRONG_LINE),
        ("tampered-fulltext", damaged, ("--mode", "fulltext"), VECTOR_LINE),
        ("tampered-fallback", damaged, ("--mode", "fulltext", "--allow-fallback"), VECTOR_LINE),
        ("tampered-auto", damaged, ("--mode", "auto"), VECTOR_LINE),
    )
    for name, archive, options, password in rejections:
        failed = search(archive, "galaxy", *options, password=password, exit_code=3)
        assert not failed.stdout, name
        assert json.loads(failed.stderr) == {
            "schema_version": 1, "error": {"code": 3, "message": AUTH_ERROR},
        }, name
        write_output(results, f"{name}.json", failed.stderr)
        receipt["rejected"][name] = {
            "exit_code": failed.returncode, "stdout_bytes": len(failed.stdout),
            "stderr_sha256": digest(failed.stderr),
        }
    receipt["checks"].extend(("wrong-passphrase", "tampered-index"))

    observed = search(damaged, "galaxy", "--mode", "metadata").stdout
    metadata = json.loads(observed)
    assert metadata == json.loads(search(sealed, "galaxy", "--mode", "metadata").stdout)
    assert metadata == reference["metadata"] and metadata["index_status"] == "not_loaded"
    assert metadata["route"] == ["metadata"]
    write_output(results, "metadata-damaged.json", observed)
    assert set(work.iterdir()) == {scratch} and not any(scratch.iterdir())


def main():
    if not __debug__:
        raise RuntimeError("verification requires unoptimized Python")
    kit = Path(__file__).resolve().parent
    results = kit / "results"
    receipt = {"schema_version": 1, "job": JOB, "status": "failed", "checks": []}
    stage = "manifest"
    try:
        manifest_bytes = (kit / "manifest.json").read_bytes()
        receipt["manifest_sha256"] = digest(manifest_bytes)
        manifest = json.loads(manifest_bytes)
        assert manifest["schema_version"] == 1 and manifest["target"] == "x86_64-pc-windows-gnullvm"
        check_manifest_files(kit, manifest)
        receipt["binaries"] = {CLI: manifest["files"][CLI]}
        receipt["fixtures"] = {name: manifest["files"][name] for name in (SEALED, DAMAGED, REFERENCE)}

        stage = "native_environment"
        environment = runpy.run_path(str(kit / ENVIRONMENT_PROBE))["environment"](kit / SEALED, False)
        assert (environment["filesystem"], environment["drive_type"]) == ("NTFS", 3)
        receipt["environment"] = environment
        stage = "macos_fixture"
        reference = json.loads((kit / REFERENCE).read_bytes())
        receipt["tamper"] = check_fixture(kit, reference)
        stage = "protected_search"
        entries = set(kit.iterdir())
        with tempfile.TemporaryDirectory(dir=kit, prefix="protected-search-native-") as temp:
            verify(kit, Path(temp), results, reference, receipt)
        stage = "input_and_residue_check"
        check_manifest_files(kit, manifest)
        assert set(kit.iterdir()) == entries
        assert (kit / "manifest.json").read_bytes() == manifest_bytes
        receipt.update(metadata_without_index_io=True, inputs_unchanged=True,
                       no_plaintext_files_remaining=True, status="passed")
        receipt["checks"].append("metadata-and-read-only")
        print(f"{len(receipt['checks'])} Windows native protected-search checks passed")
    except Exception as error:
        receipt.update(failed_stage=stage, error_type=type(error).__name__)
        # Avoid returning raw command inputs on failure.
        if isinstance(error, RuntimeError):
            receipt["error"] = str(error)[:240]
        print(f"Windows native protected search failed at {stage} ({type(error).__name__})")
    finally:
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        with (results / "receipt.json").open("x", encoding="utf-8") as output:
            json.dump(receipt, output, ensure_ascii=False, indent=2)
            output.write("\n")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
