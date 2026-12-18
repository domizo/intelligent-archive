# Phase 4 Python SDK

The SDK described in Section 11.3 of the development specification is a native extension for read-only access to local `.aiarc` files. CPython calls the Rust Core and Intelligence libraries in-process. Searching an archive uses the SDK directly and can leave the original files compressed. [Binding source](../bindings/python/src/lib.rs) · [Design decision 0012](adr/README.en.md#0012) · [Japanese](phase4-python.md)

## Installation

The local builds produce wheels for macOS arm64, Debian x86_64, and Windows x64 under `target/phase4-python/dist`. Run the examples from the repository root with CPython 3.10 or later. pip selects the wheel for its environment.

```sh
python3 -m venv target/sdk-user
target/sdk-user/bin/python -m pip install --no-index --no-deps \
  --find-links target/phase4-python/dist --only-binary=:all: intelligent-archive==0.1.0
target/sdk-user/bin/python -c 'import intelligent_archive as ia; print(ia.Archive)'
```

On Windows, use PowerShell.

```powershell
py -3 -m venv target/sdk-user
.\target\sdk-user\Scripts\python.exe -m pip install --no-index --no-deps --find-links target/phase4-python/dist --only-binary=:all: intelligent-archive==0.1.0
.\target\sdk-user\Scripts\python.exe -c "import intelligent_archive as ia; print(ia.Archive)"
```

## API

| Call | Behavior |
| --- | --- |
| `ia.open(path)` | Accepts a string or `pathlib.Path`, opens a local archive, and validates its structure. Returns an `Archive` usable with `with`. |
| `archive.list(prefix=None, after=None, limit=100)` | Returns a dictionary with UTF-8-ordered `entries` and a `next_cursor`. Keep the same filters and pass `after=next_cursor` for the next page, up to 1,000 entries per page. |
| `archive.read(path)` | Reads the whole file as `bytes`, up to 16 MiB. Verifies stored chunks and the whole-file digest. |
| `archive.read_range(path, offset, length)` | Reads a byte range as `bytes` and verifies the affected chunks. Each call reads up to 16 MiB. A zero-length read at EOF returns `b""`. |
| `archive.verify(full=False)` | Rechecks the identity of the file that was structurally validated on open. With `full=True`, also verifies all original contents and stored sections. Returns `None` on success. |
| `archive.search(query, ...)` | Accepts `mode`, `top_k`, path, extension, and size filters, a local model, and `allow_fallback`. Results include the search route, source path, and original byte positions. |
| `archive.close()` | Closes the handle. Repeated close calls are safe. Operations after close raise `ValueError`. |

A missing path raises `FileNotFoundError`. Corruption and read-budget violations raise `ValueError`. Requesting an unavailable search mode raises `NotImplementedError`. [SDK search and range-read example](usage.en.md#python-sdk)

## Build and repeat the tests

Use Rust 1.100.1, a C compiler, Python, and maturin. The Mac build used Xcode Command Line Tools. After fetching dependencies, the following commands build a source distribution from the repository root. You can build a wheel from the source distribution.

```sh
python3 -m venv target/sdk-build
target/sdk-build/bin/python -m pip install maturin==1.16.0
target/sdk-build/bin/maturin build --release --locked --offline --sdist \
  --manifest-path bindings/python/Cargo.toml --interpreter target/sdk-build/bin/python \
  --out target/phase4-python/dist
```

The SDK tests compare results from the installed wheel, CLI, fixed fixtures, and synthetic originals.

```sh
cargo build --release --locked --offline --target-dir target/phase4-python/cli \
  -p aiarc-cli --features intelligence
target/sdk-user/bin/python -I tests/phase4/python_sdk.py target/phase4-python/cli/release/aiarc
```

### Repeat on native Windows

Prepare the Windows comparison CLI and wheel. Build the kit on a Mac using the official CPython 3.13.17 x64 embeddable distribution and the pip 26.2.2 wheel bundled with CPython 3.15.2 on the Mac. The kit builder verifies both SHA-256 digests. [Prepare the Windows CLI (Japanese)](phase3-windows.md#windows実機での再実行) · [Windows x64 wheel build (Japanese)](windows.md#windows-x64向けpython-wheel)

```sh
pip_wheel="$(python3.15 -c 'import ensurepip, pathlib; print(pathlib.Path(ensurepip.__file__).with_name("_bundled") / "pip-26.2.2-py3-none-any.whl")')"
python3 tests/windows/sdk_package.py --pip-wheel "$pip_wheel" \
  --wheel target/phase4-python/dist/intelligent_archive-0.1.0-cp310-abi3-win_amd64.whl
```

On Windows, launch `START-SDK.cmd` in the generated `target/phase4-python/windows-kit`. It stages the test in a private user directory on fixed NTFS and installs the wheel into the bundled Python. Copy the resulting `sdk-…-results.zip` back and run `python3 tests/windows/check_sdk.py <results-zip>` to check the loaded extension against the distribution and compare the search results with the original bytes on the Mac.

## macOS results

On December 8, 2026 (JST), macOS 26.6.2 arm64 installed the same `cp310-abi3-macosx_11_0_arm64` wheel into independent CPython 3.10, 3.12, 3.14, and 3.15 environments. All 19 checks passed in each of five environments and the loaded extension hashes matched. macOS 11.0 is the minimum OS in the wheel tag. [Test code](../tests/phase4/python_sdk.py)

| CPython | Passed | Median Japanese full-text query with reused handle | Open and search each time |
| --- | ---: | ---: | ---: |
| 3.10.11 | 19/19 | 13.38 µs | 330.25 µs |
| 3.12.8 | 19/19 | 14.75 µs | 410.71 µs |
| 3.12.11 | 19/19 | 13.79 µs | 326.67 µs |
| 3.14.10 | 19/19 | 14.25 µs | 333.25 µs |
| 3.15.2 | 19/19 | 13.50 µs | 337.46 µs |

The tests made seven measurements per case within one process on an 8,443,859-byte synthetic archive. Opening each time includes structure validation and search index initialization. Cold storage startup was outside this benchmark. The pyenv 3.12.11 environment warned while loading BLAKE2 in hashlib, so the same wheel was also checked under 3.12.8.

The English query `telescope` and Japanese query `鉱石の` matched the CLI's file, ranking, route, and original positions. `read_range` returned the original UTF-8 bytes in both cases. Coverage included Basic, Preview, and Intelligence fixtures, an environment without CLI on PATH, concurrent reads on the same handle, semantic search and explicit fallback for missing models, the 16 MiB boundary, corruption, and changes after opening.

## Quality and dependencies

The Rust workspace passed formatting, Clippy, release builds, 51 default tests, and 52 all-features tests. The independent SDK workspace passed formatting and Clippy. Its 95 locked dependencies matched no known vulnerability in the local 1,627-entry RustSec database. All four cargo-deny categories passed with five transitive duplicate-version warnings.

The macOS wheel was 1,626,139 bytes, and the source distribution was 72,859 bytes. A locked offline release wheel was rebuilt from the source distribution, and nine public stub signatures were checked against the implementation. The extension links to Apple system libraries and frameworks. The wheel adds no Python runtime packages.

## Linux results and scope

The tests used an existing Debian Bookworm x86_64 image in Docker Desktop on the Mac. A non-root container with networking disabled built the Linux wheel and the comparison CLI. All 18 applicable checks passed in a new CPython 3.11.2 environment. The Apple English embedding path was tested on macOS. Linux verified the explicit fallback when the model is unavailable. The synthetic archive hashes matched across the two operating systems.

The `cp310-abi3-linux_x86_64` wheel was tested with glibc 2.36. General manylinux compatibility and free-threaded CPython were outside verification. The SDK opens local files. Use the CLI for HTTP ranges. [HTTP Range examples](usage.en.md#http-range-listing-reads-and-search)

## Native Windows results

On December 8, 2026 at 10:29 JST, the `cp310-abi3-win_amd64` wheel was installed offline on fixed NTFS, Windows 11 x64 build 22631, using embedded CPython 3.13.17 x64 and pip 26.2.2. All **18 of 18** applicable SDK checks passed. The loaded `.pyd` hash matched the binary in the wheel.

| Search query in the Mac-created archive | Top Windows SDK result | Route | Original bytes |
| --- | --- | --- | --- |
| `dog` | `animals.txt` | `fts5_unicode61` | `read_range` returned the same 34 bytes as the Mac original. |
| `鉱石の` | `ja.md` | `fts5_trigram` | `read_range` returned the same 49 bytes as the Mac original. |

Both languages matched the Mac CLI's search response. Without the `apple-word-en` model, semantic search raised `NotImplementedError`. Explicit fallback returned `animals.txt` using full-text search. The shared suite covered all three reference formats, ranges, pagination, concurrent reads, the 16 MiB limit, corruption, and changes after opening.

Seven Japanese full-text searches on a Windows-generated 8,443,851-byte synthetic archive had warm medians of **19.20 µs** with a reused handle and **522.00 µs** for open, search, and close. Cross-platform original verification used the same 49,811-byte archive.

The Windows wheel was 1,725,529 bytes with SHA-256 `e0b71009166c874510aa92f510fff99d347fbc64f441d575356e224e124d7833`. The retained evidence ZIP has SHA-256 `2677cfa9aaab9b432f52e20dba79c9159e9f3f1c0bdc8f6520b0d8fcb536a235`. Verify the retained local ZIP from the repository root.

```sh
python3 tests/windows/check_sdk.py --evidence docs/internal/evidence/phase4-python-windows-2026-12-08.zip
```
