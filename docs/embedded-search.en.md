# Embedded search in Codex

The development build can put an optional text index in a Basic or Preview archive. The macOS app tests below check the source bytes in a small example. The timing tests used two larger, synthetic Basic archives.

The public CLI reads the sample by scanning the original text. The embedded index was tested with an unreleased reader. The timings below measure that reader. [How direct access works](../spec/ai-access.en.md)

## Check the sample

[Download the 1,208-byte sample](../fixtures/indexed-policies.aiarc). The macOS app created it from three synthetic files. Its SHA-256 is `f83e09dac347a33614e90d3184743ddc3d8b7bc21a5e27a754ede1c3d1870e18`. The installed build 27 reader can still verify the archive and read the three original files.

Run these commands from the repository root with Rust and a C compiler. They use the sample in the checkout. The public reader ignores the optional index and scans the three text files.

```sh
cargo build --release --locked -p aiarc-cli --features mcp
cli=./target/release/aiarc
sample=fixtures/indexed-policies.aiarc
"$cli" verify "$sample" --full
"$cli" search "$sample" "dispatch cutoff" --mode literal --prefix docs --allow-scan --json
```

- Look for `bounded_original_literal` in `route` and check that `scope_coverage.complete` is true. The public reader can report `index_status` as `missing` even when the sample contains the optional index.
- The words `dispatch cutoff` occupy bytes `[21, 36)` in `docs/shipping.txt`. Offsets start at zero and exclude the end position.
- The full sentence is “The dispatch cutoff is 17:30 JST.” The 33 bytes in `[17, 50)` exclude the final newline. Their SHA-256 is `4ccb4b2092f166b96780d5efb484004ca9df04e1d03ac2c97ed5078389584af1`.

To check the citation independently on macOS, read the same bytes with the CLI and hash them directly.

```sh
"$cli" read "$sample" --path docs/shipping.txt --offset 17 --length 33 | shasum -a 256
```

In the development build, the Codex test registered just one archive at a time with a temporary, read-only MCP server. It matched the original path, byte range, content and SHA-256 for two queries in English and Japanese, each run twice on Basic and Preview. It called Codex's tools directly with no model turns. In a regular chat, your model provider may receive the paths or excerpts you share. [Basic results](../benchmarks/results/desktop-read/macos-codex-basic.json) · [Preview results](../benchmarks/results/desktop-read/macos-codex-preview.json) · [Reader compatibility](../benchmarks/results/desktop-read/macos-app-compatibility.json)

## Repeat searches

These measurements cover a literal search and verification of the cited bytes through the Codex MCP client. Each cell shows **median / 95th percentile in milliseconds**. The separate index is an additional `.iaidx` file with a trusted SHA-256. The embedded index travels with the originals in one `.aiarc`.

| Scope | No index | Separate index | Embedded index |
| --- | ---: | ---: | ---: |
| 128 logs, 16 MiB total | 32.412 / 32.711 | 0.717 / 0.812 | 0.766 / 0.885 |
| 991 small files | 4.961 / 5.488 | 0.438 / 0.542 | 0.441 / 0.576 |
| 100 small files | 0.540 / 0.647 | 0.420 / 0.506 | 0.421 / 0.542 |
| 6 files, English query | 0.464 / 0.526 | 0.458 / 0.531 | 0.419 / 0.552 |
| 6 files, Japanese query | 0.462 / 0.576 | 0.437 / 0.580 | 0.450 / 0.575 |

The 991-file case needed ten scoped calls without an index to stay within the 200-candidate limit. The indexed versions needed one. The log test used a single call in every case. Savings depend on how many candidates remain. In a separate test, changing the search term increased the number of log files scanned from one to ten. [Changed-query results](../benchmarks/results/desktop-read/codex-embedded-varied.json)

**Measurement conditions.** Apple M3 Max, 128 GiB, macOS 27.2.1 arm64, Codex CLI 0.177.4 `app-server`. The test repeated each query 30 times per method, reusing the connection after three warm-ups. The log tests used three blocks of ten runs with separate warm-ups to stay within the session budget. The OS cache stayed enabled. The test excluded index creation, startup, initial index validation, model inference and UI rendering. Speedups use unrounded medians. [450 timed trials](../benchmarks/results/desktop-read/codex-embedded.json) · [Chart generator](../benchmarks/render_embedded_search.py)

## First search and archive size

Before skipping a file for the first time, the reader checks the embedded filter against the original. It reuses the check on that connection. A new CLI process pays that cost again.

A separate stdio MCP test included startup, the archive overview, a listing of the first 20 entries and the first verified search. Each row compares medians for the same scope. Size increases apply to the complete archive.

| Scope | First search without index | First search with embedded index | Archive growth |
| --- | ---: | ---: | ---: |
| 991 files in the 1,000-file catalog | 12.673 ms | 11.550 ms | 102,288 B (+36.4%) |
| 128 logs, 16 MiB total | 38.429 ms | 56.232 ms | 525,544 B (+15.3%) |

Creating an indexed copy from an existing archive took a median of 22.534 ms for the catalog and 92.937 ms for the logs. The macOS app can also build the filter during compression. The copy timings do not measure that operation. [First-search and creation data](../benchmarks/results/desktop-read/embedded-search.json)
