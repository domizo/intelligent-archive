# Intelligent Archive usage guide

Use the macOS app, CLI, MCP server, or Python SDK to create and read Intelligent Archive files. Run the examples from the repository root unless a step changes directories. [Project overview](../README.md) · [Japanese](usage.md)

- [macOS app and Finder](#macos-app-and-finder)
- [Build and create your first archive](#build-and-create-your-first-archive)
- [AI context, full-text search, and MCP](#ai-context-full-text-search-and-mcp)
- [Python SDK](#python-sdk)
- [Stored data and limitations](#stored-data-and-limitations)
- [Verification and design references](#verification-and-design-references)

## macOS app and Finder

On an Apple Silicon Mac, install Xcode and Rust and run `./script/build_and_run.sh --build`. Move `target/macos/DerivedData/Build/Products/Release/Intelligent Archive.app` to your Applications folder and open it once. Finder previews and thumbnails use the app's two bundled Quick Look extensions.

Select an `.aiarc` file in Finder and press **Space** to open Quick Look. Select an image, video, or text file from the list. Double-click the archive to open it in the app, where **Search paths** filters files and folders and the preview pane displays the selected item without extracting it. Text previews show up to the first 64 KiB. Finder can use a representative image as the icon for archives with image previews. [Supported preview formats](quick-look-media.en.md) · [macOS build and registration](phase2.en.md)

Select a file and choose **Preview Only** next to its filename to expand the preview to the window. For formats without content preview, the app displays the filename, size, and extension when present. Use **Left** and **Right**, or the toolbar arrows, to move to the previous or next file. **Up** and **Down** jump to the first and last file. Navigation skips folders and moves across pages of filtered search results. Press **Esc** or choose **Back to List** to return to the list with the last file selected. [Search and preview](phase2.en.md#search-and-preview-in-the-app)

The app can display PDF pages in the preview pane and **Preview Only** mode without extracting the file. Use the page controls to move within the PDF and see the current page and page count. [PDF preview and limits](phase2.en.md#pdf-page-preview)

To extract files, select them and choose the blue extract button. To create an archive, drop files or folders onto the app and choose Basic or Preview, a compression level, and a new output name and parent folder.

In Finder, select files or folders and choose **Services → Compress to .aiarc** from the shortcut menu. Multiple selections create one archive. When the selected items share a folder, the save dialog starts there. [Enable and use the Finder service](phase5-finder-service.en.md)

## Windows viewer

On Windows x64, place `IntelligentArchive.exe` and `aiarc_ffi.dll` in the same folder and launch the executable. Press **Ctrl+O** to choose a local archive. Filter the list by path and select an item to view a stored text excerpt or image thumbnail. Use the CLI to create or extract archives. [Build and native Windows verification](phase4-windows-viewer.en.md)

## Web Reader

The experimental WebAssembly reader lists files, reads byte ranges, and checks archive integrity in the browser. It processes local archives with the Rust Reader and Zstandard decoder. [Build, run, and verify in a browser](phase4-web-reader.en.md)

## Lance exchange

Local exchange tools export original PNG, JPEG, and UTF-8 text bytes, segments, stored embeddings, and original byte ranges to Lance. They can build a new `.aiarc` from the exported data. [Lance commands and verification (Japanese)](phase4-lance.md)

## AI context, full-text search, and MCP

### Read an existing Basic archive with AI

Pass an existing `.aiarc` directly to the CLI or MCP server. An AI host can call `get_bootstrap` to discover capabilities and fetch only the listings, search results, text, or byte ranges it needs. The Core library and regular CLI work without a model or MCP runtime.

```sh
cargo build --release --locked -p aiarc-cli --features mcp
aiarc_bin="$PWD/target/release/aiarc"
archive="$PWD/fixtures/basic-0.1.aiarc"
"$aiarc_bin" context bootstrap "$archive" --json
"$aiarc_bin" search "$archive" hello --mode literal --prefix docs --allow-scan --json
"$aiarc_bin" read "$archive" --path docs/a.txt --offset 0 --length 5
```

To use Codex, register the local stdio server. The AI host can read the entire archive permitted at startup. A host using a cloud model may send retrieved contents off the device. Choose local inference for material that must stay on the computer. The fixture in this example contains the synthetic text `hello\n`. [Codex MCP configuration](https://developers.openai.com/codex/mcp/)

```sh
codex mcp add intelligent-archive -- "$aiarc_bin" mcp serve --allow-archive "$archive"
codex mcp get intelligent-archive
# Remove the registration when you finish.
codex mcp remove intelligent-archive
```

In the macOS app, **Connect to AI…** can copy a Codex Desktop setup prompt for the open Basic archive. For on-device questions, select **Local AI** in the toolbar. The terminal entry point is `python3 script/local_codex.py <basic-archive> <question>`. [Codex setup](desktop-ai-setup.md#copy-a-setup-prompt-for-the-open-archive) · [Set up local AI from the DMG](macos-local-ai-setup.en.md) · [Local AI source build](macos-local-ai.en.md) · [CLI startup and shutdown (Japanese)](codex-local-usage.md)

For repeated full-text searches, build a local index for the selected files. The index contains their original UTF-8 text. Use a new directory that only you can access. After changing the archive, build an index with a new name. You can delete the index file when you finish.

```sh
cache_dir="$(mktemp -d)"
cache_dir="$(cd "$cache_dir" && pwd -P)"
"$aiarc_bin" index "$archive" --include docs/a.txt --index-path "$cache_dir/search.iaidx"
"$aiarc_bin" search "$archive" hello --mode fulltext --index-path "$cache_dir/search.iaidx" --json
# Start the server manually, or pass the same index argument in Codex.
"$aiarc_bin" mcp serve --allow-archive "$archive" --index-path "$cache_dir/search.iaidx"
```

On unindexed Basic, `auto` searches metadata. For substring matches in original content, use `literal`, enable `allow_scan`, and select a path or file extension. The response reports what was searched in `scope_coverage`. Use `path`, `source_digest`, `locator.start`, and `locator.end` as evidence. Byte ranges exclude the end. [API and limits](../spec/ai-access.en.md) · [Verification and performance](ai-direct-access.en.md)

### Create an archive with an embedded index

The Intelligence-enabled CLI and MCP server provide text search and evidence retrieval. Choose files from an existing Basic or Preview archive and write the indexed archive to a new name. FTS5 uses word search for English and trigrams for Japanese, with substring matching for Japanese queries shorter than three characters. Summaries and local embeddings are independent options. Supported input includes UTF-8 plain text, Markdown, JSON, and source code.

```sh
cargo build --locked --release --target-dir target/intelligence -p aiarc-cli --features mcp
aiarc="$PWD/target/intelligence/release/aiarc"
work="$(mktemp -d)"
work="$(cd "$work" && pwd -P)"
"$aiarc" index fixtures/basic-0.1.aiarc --include docs --summaries --output "$work/notes.aiarc" --json
"$aiarc" search "$work/notes.aiarc" hello --mode fulltext --json
"$aiarc" read "$work/notes.aiarc" --path docs/a.txt --offset 0 --length 6
"$aiarc" models --json
```

Results include the original path, BLAKE3 digest, segment, original UTF-8 byte offsets, whether the value is derived, the search route, and coverage. When using a model, supply the same `--model` during indexing and search. For example, use `--model apple-word-en` with `--mode semantic` or `--mode hybrid`. The stdio MCP server reads only the archives specified at startup.

```sh
codex mcp add intelligent-archive -- "$aiarc" mcp serve --allow-archive "$work/notes.aiarc"
codex mcp get intelligent-archive
codex mcp remove intelligent-archive
```

These commands change the current user's Codex registration. The verification notes show how to test registration and removal with a temporary configuration and how to list, search, and read original ranges through Codex. [Desktop MCP setup](desktop-ai-setup.md#build-the-mcp-command-for-manual-setup) · [Phase 3 verification (Japanese)](phase3-mcp.md)

## Python SDK

The local SDK reads archives and can check a full-text match against original bytes. Install a built wheel in a virtual environment, then run this example from the repository root. [SDK build, installation, and tests](phase4-python.en.md)

```python
import intelligent_archive as ia

with ia.open("fixtures/intelligence-1.aiarc") as archive:
    hit = archive.search("hello", mode="fulltext", top_k=1)["results"][0]
    span = hit["locator"]
    original = archive.read_range(hit["path"], span["start"], span["end"] - span["start"])
    assert original == b"hello\n"
```

`list` returns a page and a cursor for the next page. `read` and `read_range` return `bytes`. `read` supports up to 16 MiB per file. Use `read_range` in pieces for larger files and `verify(full=True)` to check the entire archive.

## HTTP Range listing, reads, and search

Build the CLI with `remote` to open a static archive on an HTTPS server that supports ranges and a strong ETag. Enable `intelligence` for full-text search. Set `ARCHIVE_URL` to an authorized object URL.

```sh
cargo build --locked --release --target-dir target/phase4 -p aiarc-cli --features remote,intelligence
aiarc="$PWD/target/phase4/release/aiarc"
"$aiarc" remote list "$ARCHIVE_URL" --limit 10 --json
"$aiarc" remote read "$ARCHIVE_URL" --path docs/ja.md --offset 0 --length 9
"$aiarc" remote search "$ARCHIVE_URL" '鉱石の' --mode fulltext --json
```

Set `--allow-host HOST`, `--max-transfer-bytes N`, or `--max-requests N` between `remote` and the operation. `--stats new-stats.json` records requests, bytes transferred, and cache hits. The reader stops if the object changes or a response range differs from the request. When streaming an entire file to stdout, check the command's exit status. The documented local test creates a synthetic archive and a loopback server. [Phase 4 commands and verification (Japanese)](phase4.md)

## Use the prebuilt CLI

Release `v0.2.1` provides prebuilt Linux and Windows CLIs. The executable reports `aiarc 0.1.0`. Each package includes the MIT license and third-party notices. Run the instructions for your platform in a new, empty working directory. They check the package against the release's SHA-256 list before running the CLI. [Release and checksums](https://github.com/domizo/intelligent-archive/releases/tag/v0.2.1) · [Sample Basic archive](../fixtures/basic-0.1.aiarc)

### Linux x86_64

The binary requires glibc 2.34 or later. Run the following in a shell with `curl`, `tar`, and `sha256sum`.

```sh
(
  set -e
  release='https://github.com/domizo/intelligent-archive/releases/download/v0.2.1'
  bundle='aiarc-v0.2.1-linux-x86_64.tar.gz'
  curl --proto '=https' --proto-redir '=https' -fLO "$release/$bundle"
  curl --proto '=https' --proto-redir '=https' -fLO "$release/SHA256SUMS"
  awk -v bundle="$bundle" '$2 == bundle { print }' SHA256SUMS | sha256sum --check -
  tar -xzf "$bundle"
  cd "${bundle%.tar.gz}"
  curl --proto '=https' --proto-redir '=https' -fLO https://raw.githubusercontent.com/domizo/intelligent-archive/18d9439b89eab060756c584f11e5cea08432f6f0/fixtures/basic-0.1.aiarc
  ./aiarc --version
  ./aiarc list basic-0.1.aiarc
  ./aiarc verify basic-0.1.aiarc --full
  ./aiarc extract basic-0.1.aiarc --output restored
)
```

### Windows x64

Run the following in PowerShell. The executable is unsigned, so Windows may display a SmartScreen warning.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $release = 'https://github.com/domizo/intelligent-archive/releases/download/v0.2.1'
    $bundle = 'aiarc-v0.2.1-windows-x86_64.zip'
    Invoke-WebRequest -UseBasicParsing -Uri "$release/$bundle" -OutFile $bundle
    Invoke-WebRequest -UseBasicParsing -Uri "$release/SHA256SUMS" -OutFile SHA256SUMS
    $pattern = '^([0-9a-fA-F]{64})\s+' + [regex]::Escape($bundle) + '$'
    $checksum = @(Select-String -LiteralPath SHA256SUMS -Pattern $pattern)
    if ($checksum.Count -ne 1 -or
        (Get-FileHash -LiteralPath $bundle -Algorithm SHA256).Hash -ne $checksum[0].Matches[0].Groups[1].Value) {
        throw 'The package SHA-256 did not match SHA256SUMS.'
    }
    Expand-Archive -LiteralPath $bundle -DestinationPath .
    Push-Location ($bundle -replace '\.zip$', '')
    try {
        Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/domizo/intelligent-archive/18d9439b89eab060756c584f11e5cea08432f6f0/fixtures/basic-0.1.aiarc' -OutFile basic-0.1.aiarc
        .\aiarc.exe --version
        if ($LASTEXITCODE -ne 0) { throw 'CLI startup failed.' }
        .\aiarc.exe list basic-0.1.aiarc
        if ($LASTEXITCODE -ne 0) { throw 'Archive listing failed.' }
        .\aiarc.exe verify basic-0.1.aiarc --full
        if ($LASTEXITCODE -ne 0) { throw 'Archive verification failed.' }
        .\aiarc.exe extract basic-0.1.aiarc --output restored
        if ($LASTEXITCODE -ne 0) { throw 'Archive extraction failed.' }
    } finally {
        Pop-Location
    }
}
```

Both examples list `docs/a.txt`, fully verify the sample, and restore the file to `restored/docs/a.txt`.

## Build and create your first archive

Install Rust 1.100.1 and a C compiler. Use the Xcode Command Line Tools on macOS, a C toolchain on Linux, or the Visual Studio Build Tools C++ workload for Windows MSVC. A normal rustup setup selects the toolchain in `rust-toolchain.toml`. A developer checkout with a prepared `.local-ia/env` can load it with `source .local-ia/env` from the repository root.

This POSIX-shell example uses a new working directory so you can run it again.

```sh
cargo build --workspace --release --locked
aiarc="$(pwd -P)/target/release/aiarc"
work="$(mktemp -d)"
cd "$work" && cd "$(pwd -P)"
mkdir -p source/docs source/empty
printf 'hello archive\n' > source/docs/note.txt

"$aiarc" pack source --output sample.aiarc --compression balanced
"$aiarc" inspect sample.aiarc --json
"$aiarc" list sample.aiarc --prefix docs/ --limit 100 --json
"$aiarc" read sample.aiarc --path docs/note.txt --offset 0 --length 5 > excerpt.bin
"$aiarc" verify sample.aiarc --structure
"$aiarc" verify sample.aiarc --full --json
"$aiarc" extract sample.aiarc --path docs/note.txt --output selected
"$aiarc" extract sample.aiarc --output restored
cmp source/docs/note.txt restored/docs/note.txt
```

On Windows, the executable is `target\release\aiarc.exe`. For binary reads, use redirection that preserves the raw bytes.

## Zstandard dictionaries for small files

For similar small files, pass a trained dictionary to `pack --dictionary`. This example trains the dictionary from a separate file set with the Zstandard CLI.

```sh
zstd --train --maxdict=4096 training/*.txt -o corpus.zdict
aiarc pack source --dictionary corpus.zdict --output sample-dict.aiarc
aiarc verify sample-dict.aiarc --full
```

The writer uses dictionary compression for chunks up to 4 KiB when it reduces the stored size. The archive carries the dictionary that was used. Train on data suitable for sharing because the dictionary can contain fragments of the training files. Include the dictionary when comparing whole-archive sizes. Omit `--dictionary` to exchange archives with older CLI versions or import them into Snapshot 0.2. [Dictionary verification and size comparisons (Japanese)](phase5-dictionary.md)

## Incremental updates and snapshots

Prepare the current file set as Basic 0.1 and add it to a local Snapshot 0.2 history. `snapshot update` reuses chunks from the preceding generation and appends new chunks. Ordinary `list`, `read`, and `extract` open the latest committed generation. `snapshot export` writes a selected generation to a new Basic 0.1 archive that older clients can read.

```sh
aiarc snapshot create initial.aiarc --output history.aiarc
aiarc snapshot update history.aiarc changed.aiarc
aiarc snapshot list history.aiarc --json
aiarc snapshot export history.aiarc --generation 1 --output first.aiarc
aiarc snapshot compact history.aiarc --keep-last 1 --output compacted.aiarc --json
```

Deleted files remain in earlier generations. If the reader reports an incomplete append, `aiarc snapshot recover history.aiarc` returns the history to the end of the last committed generation. `snapshot compact` copies the selected latest generations into a new 0.2 history, numbers them starting at 1, and reports the mapping. The source history remains a separate file. [Snapshot verification (Japanese)](phase5-snapshots.md) · [Compaction verification (Japanese)](phase5-compaction.md)

## Encryption and detached signatures

`protect encrypt` wraps a complete 0.1 or 0.2 archive in a passphrase-protected 0.3 archive. `protect list`, `read`, `extract`, and `verify` read the encrypted wrapper. `signature sign` creates a detached signature for the whole archive. The recipient verifies it with a public key that they trust through a separate channel.

Build with the default `protection` feature and add `--features intelligence` to search an encrypted index with `aiarc protect search`. Search uses authenticated reads and can run without creating a plaintext archive. [Protection and key management (Japanese)](phase5-protection.md) · [0.3 format (Japanese)](../spec/format-0.3.md)

## Read-only Linux mount

The experimental `aiarc-mount` command lists and reads Basic 0.1 files through Linux FUSE, including Basic archives that use a Zstandard dictionary. [Requirements, commands, and verification (Japanese)](phase5-mount.md)

## ZIP conversion

`experiments/zip_exchange.py` converts between ZIP and Basic 0.1. The tests compared paths and original file bytes on macOS and Linux. [Supported cases and reproduction (Japanese)](phase5-zip-exchange.md)

## Local delta sync

`aiarc sync` sends a Basic archive or a selected Snapshot generation to a local store. Updates reuse stored chunks and commit when the specified HEAD matches. Restore a current or earlier committed revision to one Basic 0.1 file.

`aiarc sync compact STORE --output NEW_STORE` verifies all committed history and copies it to a new store. It drops objects left unreferenced after operations such as an interrupted update. Existing manifests can still retrieve earlier revisions. [Delta sync examples (Japanese)](phase5-delta-sync.md) · [Store compaction (Japanese)](phase5-sync-compaction.md)

S3-compatible delta sync was tested with a local emulator and a dedicated private Cloudflare R2 bucket. The tests covered conditional updates, interrupted commits and retries, and restoration to one Basic archive. [S3 loopback test (Japanese)](phase5-s3-sync.md) · [R2 service test (Japanese)](phase5-r2-sync.md)

## CLI command contracts

| Command | Inputs and output |
| --- | --- |
| `pack` | Takes one input directory and stores paths relative to that directory. The output must be a new filename outside the input tree. Fast, balanced, and high use Zstandard levels 1, 3, and 15. `--dictionary` takes a trained Zstandard dictionary up to 4 KiB. |
| `inspect` | Reports sizes in bytes, flags, counts, chunk counts by codec, unknown optional sections, and warnings. If the archive uses dictionary compression, JSON includes `has_zstd_dictionary` and `zstd_dictionary_chunks`. `size_fraction` divides stored length by logical length. `compression_ratio` is the inverse, and `saving` is one minus `size_fraction`. All three are null when logical length is zero. |
| `list` | Matches a canonical prefix on path-component boundaries and includes the directory itself. Results use UTF-8 byte order, with a default of 100 and a maximum of 1,000 entries. Pass the previous `next_cursor` to `--after`. Null marks the end. Human-readable output escapes invisible and bidirectional control characters. Use JSON for exact paths and cursors. |
| `read` | Set both offset and length, or omit both to stream the entire file and verify its digest at the end. A range can cover at most 16 MiB and can be zero-length at EOF. A range read verifies the affected chunks. Bytes already written to stdout remain if a later read fails. |
| `extract` | Repeat `--path` to select multiple entries. Selecting a directory includes its descendants. The output is a new directory name. The full selection is verified before publication. |
| `verify` | The default structure mode checks Header, Footer, Directory, and METADATA. Full verification also checks original files, chunks, used dictionaries, and the stored hashes of unknown optional sections. |

`read` writes raw original bytes to stdout. For other commands, `--json` returns one JSON object on stdout on success. A failure writes a diagnostic such as `{"schema_version":1,"error":{"code":3,"message":"..."}}` on stderr. Use `code` in scripts. Successful responses include `schema_version: 1`. Command-specific fields include `packed` for `pack`, `extracted` and `warnings` for `extract`, `verified` for `verify`, and `entries` and `next_cursor` for `list`. In a listing, a file's `content_digest` is lowercase hexadecimal BLAKE3 and a directory's is null.

| Exit code | Meaning |
| --- | --- |
| 0 | Success |
| 1 | Other error, reserved |
| 2 | Invalid command-line arguments |
| 3 | Corruption, invalid structure, or integrity mismatch |
| 4 | Unsupported format or feature |
| 5 | I/O failure, permission error, or missing input |
| 6 | Size, count, memory, time, or similar limit |
| 7 | Policy rejection such as an output collision, invalid path, invalid range, or changed input |

## Stored data and limitations

Basic preserves regular file bytes, portable UTF-8 paths, and empty directories. It records mode and modification time when available and restores what the destination can safely represent. Warnings report rounded attributes and permission restrictions. ACLs, extended attributes, alternate data streams, ownership, hard-link relationships, and sparse allocation are outside Basic's scope. `pack` creates Basic 0.1. Use the dedicated protection and signature commands when needed.

Choose an existing output parent you control. Use physical paths for the input root and output parent, including their ancestors. On macOS, `pwd -P` can resolve the physical path of a trusted working directory under `/tmp` or `/var`. On Windows, choose a parent that does not inherit permissions for other users. Use filesystem snapshots when you need a consistent point-in-time view of data that other processes can edit concurrently.

## Verification and design references

See [Check CLI packages before release](cli-package-check.md) for the Windows and Linux package verifier and its manual GitHub Actions workflow.

### Public documentation link checks

The [Documentation links workflow](../.github/workflows/documentation-links.yml) follows links from both READMEs and checks tracked files, headings, and references to the retired private repository on pushes and pull requests. Pushes to the public repository, scheduled weekly runs, and manual runs also check public release notes and external pages. When a publisher requires browser verification, the workflow reports the affected link in its log.

To reproduce the repository checks and their tests locally, use Python 3.10 or later.

```sh
python3 -m venv target/doc-links
target/doc-links/bin/python -m pip install --require-hashes --only-binary=:all: -r tests/doc-links-requirements.txt
target/doc-links/bin/python -B tests/doc_links.py
target/doc-links/bin/python -B script/check_doc_links.py
```

### Build, test, and audit the code

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
cargo test --workspace --no-default-features --locked
cargo build --workspace --release --locked
cargo install --locked cargo-audit@0.23.0 cargo-deny@0.22.3 cargo-fuzz@0.13.2
cargo deny check
cargo audit --deny warnings
rustup toolchain install nightly --profile minimal
mkdir -p fuzz/corpus/parse_archive
cp fixtures/basic-0.1.aiarc fuzz/corpus/parse_archive/golden
cp fuzz/seeds/* fuzz/corpus/parse_archive/
cargo +nightly fuzz run parse_archive -- -max_total_time=60 -max_len=16384 -rss_limit_mb=1024
```

- [Development specification](../DEVELOPMENT_SPEC.en.md) and [format specification and reference fixtures](../spec/format-0.1.en.md)
- [Architecture](architecture.en.md) and [design decisions](adr/README.en.md)
- [Security and dependency audit](security.en.md) and [direct access benchmarks](ai-direct-access.en.md#performance)
- Historical records in Japanese include [Phase 0](phase0.md), [Phase 1](phase1.md), [development status](status.md), [verification results](verification.md), [native Windows and NTFS procedures](windows-native.md), [archive exchange](windows.md), [Core CI reproduction](r06.md), and [benchmark reproduction](../benchmarks/README.md).
