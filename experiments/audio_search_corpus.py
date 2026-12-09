"""Generate short English speech fixtures with the installed macOS voice."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import wave


RATE = 16_000
SAMPLE_BYTES = 2
VOICE = "Samantha"
WORDS_PER_MINUTE = 150
MTIME = 946684800
LEADING_MS = 1_000
GAP_MS = 3_000
TRAILING_MS = 1_000
LAYOUT = (
    ("147208.wav", (
        ("volcano", "The volcano sent clouds of smoke high into the sky."),
        ("telescope", "We pointed the telescope at the moon after sunset."),
    )),
    ("381624.wav", (
        ("bicycle", "She rode her bicycle through the park before breakfast."),
        ("violin", "The violin player began a quiet song during the concert."),
    )),
    ("796503.wav", (
        ("dolphin", "A dolphin swam beside the boat in the open ocean."),
        ("lighthouse", "The lighthouse guided the sailors back to the harbor."),
    )),
)


def speak(text, scratch, ordinal):
    speech = scratch / f"{ordinal}.aiff"
    converted = scratch / f"{ordinal}.wav"
    subprocess.run(
        ["/usr/bin/say", "-v", VOICE, "-r", str(WORDS_PER_MINUTE), "-o", speech, text],
        check=True,
        timeout=30,
    )
    subprocess.run(
        ["/usr/bin/afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", speech, converted],
        check=True,
        timeout=30,
    )
    with wave.open(str(converted), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(),
                audio.getcomptype()) != (1, SAMPLE_BYTES, RATE, "NONE"):
            raise ValueError("expected 16 kHz mono signed PCM")
        count = audio.getnframes()
        if not RATE <= count <= 8 * RATE:
            raise ValueError("speech fixture must contain 1–8 seconds of synthesized audio")
        pcm = audio.readframes(count)
    if len(pcm) != count * SAMPLE_BYTES or not any(pcm):
        raise ValueError("speech synthesis produced incomplete or silent PCM")
    return pcm


def silence(milliseconds):
    return bytes(milliseconds * RATE // 1_000 * SAMPLE_BYTES)


def floor_ms(samples):
    return samples * 1_000 // RATE


def ceil_ms(samples):
    return (samples * 1_000 + RATE - 1) // RATE


def make_clip(entries, scratch, offset):
    pcm = bytearray(silence(LEADING_MS))
    utterances = []
    for index, (query, text) in enumerate(entries):
        if index:
            pcm.extend(silence(GAP_MS))
        start = len(pcm) // SAMPLE_BYTES
        pcm.extend(speak(text, scratch, offset + index))
        end = len(pcm) // SAMPLE_BYTES
        utterances.append({
            "start_ms": floor_ms(start), "end_ms": ceil_ms(end),
            "start_sample": start, "end_sample": end, "text": text, "query": query,
        })
    pcm.extend(silence(TRAILING_MS))
    return pcm, utterances


def generate(root):
    if root.exists() or root.is_symlink():
        raise FileExistsError(f"choose a new output directory: {root}")
    with tempfile.TemporaryDirectory(prefix="aiarc-speech-fixture-") as directory:
        scratch = Path(directory)
        clips = [
            (name, *make_clip(entries, scratch, offset * len(entries)))
            for offset, (name, entries) in enumerate(LAYOUT)
        ]

    root.mkdir(mode=0o700)
    source = root / "source"
    source.mkdir()
    manifest = {
        "schema_version": 1,
        "voice": VOICE,
        "words_per_minute": WORDS_PER_MINUTE,
        "sample_rate": RATE,
        "files": [],
    }
    for name, pcm, utterances in clips:
        path = source / name
        with path.open("xb") as output, wave.open(output, "wb") as audio:
            audio.setparams((1, SAMPLE_BYTES, RATE, 0, "NONE", "not compressed"))
            audio.writeframes(pcm)
        frames = len(pcm) // SAMPLE_BYTES
        manifest["files"].append({
            "path": name,
            "sha256": sha256(path.read_bytes()).hexdigest(),
            "duration_ms": ceil_ms(frames),
            "sample_frames": frames,
            "utterances": utterances,
        })

    control = source / "916732.txt"
    data = b"Synthetic non-audio control for speech retrieval.\n"
    control.write_bytes(data)
    manifest["non_audio"] = [{"path": control.name, "sha256": sha256(data).hexdigest()}]
    with (root / "manifest.json").open("x", encoding="utf-8") as output:
        json.dump(manifest, output, indent=2)
        output.write("\n")

    for path in sorted(root.rglob("*"), reverse=True):
        os.utime(path, (MTIME, MTIME))
    os.utime(root, (MTIME, MTIME))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new corpus directory")
    generate(parser.parse_args().output)


if __name__ == "__main__":
    main()
