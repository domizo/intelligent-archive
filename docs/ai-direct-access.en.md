# AI Direct Access implementation and verification

This report records the December 9, 2026 direct access milestone. Existing Basic 0.1 archives can provide metadata, search, and original byte ranges to an authorized AI host. DA-0 through DA-4 were completed. The tests covered direct access and creating and searching private indexes on macOS, Linux, and native Windows on fixed NTFS. DA-T18 exercised evidence-based answers with a local MCP host and a real model. Release task P5-131 was pending at this milestone. [API specification](../spec/ai-access.en.md) · [Design decision 0039](adr/README.en.md#0039) · [Japanese](ai-direct-access.md)

## Baseline and implementation

At the start of development, the local `main` had no commits and the existing source and verification files were untracked. The review covered the lockfile, Core and other readers, the 0.1–0.3 specifications, fixed fixtures, Phase 3 indexing and MCP, and three-OS CI. The macOS workspace passed 67 tests before the changes.

| Requirements | Starting point | Implementation |
| --- | --- | --- |
| DA-R01 and R02 | Basic file listings, metadata, and range reads already worked. MCP text retrieval mainly used stored segments. | Reused binary search, Raw and Zstandard including dictionaries, BLAKE3, and the verified LRU in the shared Reader. Exposed original UTF-8 and evidence through the SDK and MCP. |
| DA-R03 and R09 | Partial reads and measurements existed. Per-request decoding, cumulative activity, and measured results needed more coverage. | Checked budgets before chunk processing. Measured metadata and index reads, physical DATA, decoding, cache, logical scanning, and MCP output independently. |
| DA-R04 and R07 | L0–L5, file IDs, and original digests existed. Basic needed a dynamic bootstrap and original text locator. | Generates L0 from verified Directory and METADATA. Reports capabilities, evidence, ranges read, and whether the reported verification is partial. |
| DA-R05 | FTS5, Japanese and English search, route reporting, and optional embedded indexes existed. Basic needed literal scanning and a sidecar index. | Added scoped, budgeted scanning, exclusive creation and invalidation of private `.iaidx` files, and per-request coverage. Existing `index --output` and models remain available. |
| DA-R06 and R08 | The official rmcp stdio server exposed nine tools, a startup allowlist, and per-call limits. | Added `get_bootstrap` and `get_context` for 11 tools in total. Added pinned handles, link rejection, opaque cursors, cumulative reservations, cancellation, structured errors, and response limits. |
| DA-R10 | CLI `intelligence` and `mcp` features were optional. | Reused the two features with no additional locked dependencies. Basic can build without SQLite, MCP, HTTP, or models. |

The existing wire format is preserved. The Basic fixture has SHA-256 `1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf`. Reading `docs/a.txt` without an index returned `hello\n`. Regression coverage for Preview, Intelligence, dictionaries, snapshots, and encryption was retained. MCP accepts 0.1 files. Use the dedicated CLI operations for 0.2 and 0.3. [Basic fixture](../fixtures/basic-0.1.aiarc)

## Acceptance tests

| Test | Observed result |
| --- | --- |
| DA-T01 and T02 | Retrieved attributes, text, and ranges from the old Basic fixture without conversion. Open, inspect, list, and bootstrap each read and decoded zero original DATA bytes using the instrumented reader. |
| DA-T03–T06 | Covered multiple and repeated ranges, boundaries, empty files, EOF, Raw, Zstandard, dictionaries, UTF-8, BOM, CRLF, and long lines. Rejected corrupt selected chunks, directories, huge or overflowing ranges, and invalid characters. Ranges independent of the corruption still worked. Failed reads were excluded from the cache. |
| DA-T07 | Compared metadata, English and Japanese literal search, unicode61, trigrams, and short Japanese queries against original bytes. Covered search terms spanning a 64 KiB window, partial scans, records outside the index scope, and overlapping FTS segments. |
| DA-T08 | Rejected stale, corrupt, and overly permissive indexes. On macOS and Linux a 4,096-byte file limit ended an actively writing subprocess with SIGXFSZ. The archive hash matched before and after, with no temporary output left. A retry published a 49,224-byte index and a third run preserved it. |
| DA-T09 and T10 | Exercised real stdio initialize, tool discovery, and calls. Rejected disallowed IDs, host paths, links, invalid selectors, and unpublished tools. Validated 11 input schemas and five principal response types with a local JSON Schema validator. |
| DA-T11 and T12 | Round-tripped up to 256 KiB of original data in Base64. Checked real frame limits, reduced session budgets, concurrent reservations, charging failed calls, deadlines, changed inputs or denied writes, and invalid cursors. On macOS and Linux, a fixed seed exercised 64 ranges, 64 cursor mutations, 64 unknown arguments, and two scope mismatches. |
| DA-T13 and T14 | Returned instruction-like synthetic text as data. macOS vnode monitoring detected zero changes in the test directory during MCP calls. Archive hashes matched before and after. Host interpretation of untrusted text is a separate concern. |
| DA-T15 and T16 | Cross-checked ranges and digests across SDK, CLI, and MCP. Built Basic, no-default-features plus intelligence, no-default-features plus MCP, and default plus MCP. MCP enables intelligence. Wasm32 Core also built without default features. |
| DA-T17 | Two synthetic 1 GiB datasets with 1,028 ordinary files passed latency, partial I/O, response, and original-data protection checks. See the measurements below. |
| DA-T18 | A temporary registration in the real Codex app-server retrieved Basic bootstrap information, searched, and verified original text and ranges. A separate local MCP host with gpt-oss-20b produced a grounded answer. A loopback relay handled Responses API differences for `codex exec`, which found `hello` in `docs/a.txt` and cited `[0, 6)`. [Relay investigation (Japanese)](codex-local-model.md) |

[Reader and UTF-8 tests](../crates/aiarc-intelligence/tests/access.rs) · [Search tests](../crates/aiarc-intelligence/tests/direct_search.rs) · [Index interruption test](../tests/direct_index_interrupt.py) · [MCP and model evidence](../benchmarks/results/ai-direct-mcp.json) · [Regression and audit evidence](../benchmarks/results/ai-direct-validation.json)

## Performance

The release build ran on an Apple M3 Max with 128 GiB RAM, macOS 26.6.2, local APFS, and Rust 1.100.1. Each dataset contained documents and code including Japanese text, a 5.5 MB text file, and a fully written 1 GiB binary. One dataset repeated the same 1 MiB block and the other used a deterministic, non-repeating pseudorandom stream. Both had a logical size of 1,079,280,773 bytes. After one warm-up, a real MCP client measured 25 warm calls and used the 24th in ascending order for p95. Cold calls used a new reader with the OS disk cache in place.

| Metric | Repeating dataset | Non-repeating dataset |
| --- | ---: | ---: |
| Stored archive size | 1,310,104 B | 1,074,651,557 B |
| Unique chunks | 1,054 | 14,508 |
| Bytes read to open Basic | 134,511 B | 870,268 B |
| Original DATA for open, list, and bootstrap | 0 B | 0 B |
| Metadata search p95 | 0.273 ms | 0.248 ms |
| Full-text sidecar search p95 | 0.226 ms | 0.210 ms |
| Basic 64 KiB original read p95 | 0.449 ms | 0.469 ms |
| Peak RSS, Basic MCP process | 12.45 MiB | 13.67 MiB |
| Peak RSS, indexed MCP process | 15.91 MiB | 16.78 MiB |
| Build and publish sidecar | 47.438 ms | 28.799 ms |
| Full Core extraction for comparison | 858.848 ms | 1,536.693 ms |

Cold 4 KiB, 64 KiB, and 1 MiB reads in the non-repeating dataset fetched 89,102, 155,338, and 1,100,094 DATA bytes across one, two, and thirteen chunks. Repeating each read fetched zero DATA bytes. A 64 KiB read of compressed text validated and decoded 524,288 bytes across two chunks from 86 stored bytes. The two counts measure different work.

Each sidecar was 303,176 bytes and indexed 38,949 original bytes from 1,026 files. The coverage report marked one large text file above the size limit and one unsupported binary. Indexed text search read and decoded zero original DATA bytes. Basic bootstrap was 2,025 bytes, and the MCP frame for a 64 KiB original read was 88,688 bytes. A Japanese literal query scoped to the 55-byte `src/auth.py` scanned 55 bytes and returned `紫水晶` at `[32, 41)`. Full extraction ran in a separate process and folder, with SHA-256 checks for all extracted files.

These latency measurements cover the synthetic data on this Mac. Timing at 10 GiB or 100 GiB, and timing on other operating systems, were outside this test. [Benchmark script](../benchmarks/direct_access.py) · [Repeating dataset](../benchmarks/results/ai-direct-access.json) · [Non-repeating dataset](../benchmarks/results/ai-direct-unique.json)

## Quality checks and coverage

- On macOS, 79 default, 81 all-features, and 77 no-default-features tests passed. The separately excluded TLS test passed with a temporary local CA. Format, Clippy with default and all features, and release builds exited successfully. Existing `protect search` checks covered three English, Japanese, and original-data tests, four authentication rejections, and two pre-unlock condition rejections. Six Finder fixture checks, 48 Quick Look snapshot checks, and 16 app model tests passed. Finder reinstallation from the distribution build was outside this milestone.
- In an offline Debian Bookworm x86_64 container, all features passed 77 tests with one routine exclusion. Real stdio, private index creation, original byte comparisons, index interruption, and retry checks passed. The performance comparison uses the Mac measurements.
- On fixed NTFS on native Windows x64, two SDK and five search checks passed. The 49,224-byte private index worked through real MCP and the existing Basic `docs/a.txt` matched `hello\n`. Bootstrap and warm indexed search read and decoded zero original DATA bytes. All three archive SHA-256 digests matched before and after. No output was added to the archive folder.
- The returned Windows ZIP SHA-256 was `e4f5bf9e713a7f17f6af30c96b49dc3c387b8537c6ee6082c4df4d3667a51e5e`. The Mac checked the logs, executables, and two fixtures against the sent kit. A Mac archive independently built from the same original showed `署名` at `[0, 6)` and `authenticate` at `[39, 51)` in `src/auth.py`. Paths, ranges, and original BLAKE3 matched Windows. [Evidence verification](../benchmarks/results/ai-direct-validation.json)
- Wine passed two SDK checks and three of five search checks using the same Windows build. The two remaining work directories inherited Everyone access, so successful index publication was rejected by the privacy check. [Wine results](../benchmarks/results/ai-direct-windows-wine.json)
- The final source completed 655,263 direct request fuzz iterations, 806,473 Core iterations, and 703,974 Intelligence iterations. There were zero matches across 312 workspace and 87 fuzz dependencies against the local 1,627-entry RustSec database. All four cargo-deny categories passed with ten existing duplicate-version warnings. The milestone changed no locked packages.
- The `codex exec` and gpt-oss-20b check used a loopback relay to translate namespaced MCP definitions. A local terminal command starts Codex and the relay for one archive on macOS. [Start and stop the local relay (Japanese)](codex-local-usage.md)

## Reproduction

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --all-features --locked -- -D warnings
cargo test --workspace --locked
cargo test --workspace --all-features --locked
cargo test --workspace --no-default-features --locked
cargo build --workspace --release --locked
cargo build --release --locked -p aiarc-cli --features mcp
cargo build --release --locked -p aiarc-intelligence --example direct_index_io -p aiarc-core --example io_probe
python3 -B crates/aiarc-mcp/tests/stdio.py target/release/aiarc
python3 -B tests/direct_properties.py target/release/aiarc
python3 -B tests/direct_index_interrupt.py target/release/aiarc  # macOS or Linux
# Use a test Python environment with jsonschema 4.x.
python3 -B tests/direct_schemas.py target/release/aiarc
# Use macOS and Python 3.10 or later. Choose a new output file.
python3 -B benchmarks/direct_access.py target/release/aiarc target/release/examples/io_probe target/release/examples/direct_index_io target/direct-measurement.json --layout unique
```

The locally tested macOS CLI had SHA-256 `66f0b7a07ea13ce5b15453b30407a795001aec9a7678eb87b3c82df0fc4e1fb6`. The Windows x64 CLI had SHA-256 `d3dbf06249ff12e04dd444fa3090f107971dc9288b238fc22902eeab1a926e0d`.
