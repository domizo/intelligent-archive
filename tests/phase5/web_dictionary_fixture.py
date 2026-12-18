"""Prepare the Windows return and local dictionary regression fixtures."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile

from windows_dictionary_package import ROOT, dictionary_bytes
from windows_dictionary_return import read_return_files


EVIDENCE = ROOT / "docs/internal/evidence/phase5-dictionary-native-2026-12-08.zip"
EVIDENCE_SHA256 = "1ac3165e209a90d1010976c93ff40609f465b9924daa7fa265a200150275ea5a"


def load_windows_archive():
    with EVIDENCE.open("rb") as source:
        evidence = source.read((1 << 20) + 1)
    if len(evidence) > 1 << 20 or sha256(evidence).hexdigest() != EVIDENCE_SHA256:
        raise ValueError("unexpected native Windows evidence")
    with ZipFile(io.BytesIO(evidence)) as bundle:
        returned = bundle.read("windows/returned.zip")
        receipt = json.loads(bundle.read("windows/verified.json"))
    with tempfile.TemporaryDirectory(prefix="aiarc-web-dictionary-") as temporary:
        result = Path(temporary) / "returned.zip"
        result.write_bytes(returned)
        archive = read_return_files(result, {"windows.aiarc": 2 << 20})["windows.aiarc"]
    expected = receipt["windows_to_macos"]["sha256"]
    if sha256(archive).hexdigest() != expected:
        raise ValueError("Windows archive differs from the verified return")
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for browser fixtures")
    output = parser.parse_args().output
    fixed = (ROOT / "fixtures/dictionary-0.1.aiarc").read_bytes()
    dictionary = dictionary_bytes(fixed)
    if fixed.count(dictionary) != 1:
        raise ValueError("expected one fixed dictionary")
    damaged = bytearray(fixed)
    damaged[fixed.index(dictionary) + len(dictionary) - 1] ^= 1
    fixtures = {
        "windows.aiarc": load_windows_archive(),
        "dictionary-0.1.aiarc": fixed,
        "damaged-dictionary.aiarc": damaged,
        "basic-0.1.aiarc": (ROOT / "fixtures/basic-0.1.aiarc").read_bytes(),
    }
    output.mkdir()
    for name, data in fixtures.items():
        with (output / name).open("xb") as file:
            file.write(data)


if __name__ == "__main__":
    main()
