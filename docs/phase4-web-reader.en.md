# Phase 4 Web Reader feasibility test

This prototype runs the Rust `ArchiveReader`, Zstandard C decoder, and BLAKE3 in WebAssembly. Select an `.aiarc` file to list entries, read byte ranges, and check integrity. A worker loads only the needed parts. During testing, HTTP traffic was limited to loading the page, JavaScript, and Wasm from loopback. [Design decision 0014](adr/README.en.md#0014) · [Web interface and worker source](../apps/web) · [Japanese](phase4-web-reader.md)

## Build and run

Install Rust 1.100.1, the Wasm target, a Clang toolchain that can emit Wasm, `llvm-ar`, and `wasm-bindgen-cli` 0.2.130. The Mac test used Apple Clang 21 and LLVM-MinGW's `llvm-ar` 23.1.7. Put the tools on `PATH` or point `CC_wasm32_unknown_unknown` and `AR_wasm32_unknown_unknown` to them. [Build script](../script/build_web_reader.sh)

```sh
rustup target add wasm32-unknown-unknown
cargo install wasm-bindgen-cli --version 0.2.130 --locked
./script/build_web_reader.sh
python3 -m http.server 8765 --bind 127.0.0.1 --directory target/phase4-web/dist
```

If dependencies are cached, build with `./script/build_web_reader.sh --offline`. Open [the local reader](http://127.0.0.1:8765/) and choose `fixtures/basic-0.1.aiarc`. Reading three bytes at offset 1 from `docs/a.txt` displays `ell`.

To bundle the static files, run `tar -czf target/phase4-web/web-reader.tar.gz -C target/phase4-web/dist .`. Deploy the contents to one directory on an approved static host and serve `.wasm` as `application/wasm`. This feasibility test served the site only on loopback.

## Browser measurements

On December 8, 2026 (JST), the test used macOS 26.6.2 on arm64. File selection and Japanese text display were exercised in the embedded Codex browser. Chromium 151.0.7922.34 passed **13 of 13 automated checks**. The interface was checked at 1360 × 920 and 390 × 844. The tests observed zero console warnings or errors and zero HTTP archive uploads. [Browser test](../tests/phase4/web_reader.mjs)

| Operation | Original bytes returned | Bytes read from the File object | DATA bytes |
| --- | ---: | ---: | ---: |
| Open an 8,394,945-byte mixed fixture | — | 6,041 bytes in four reads | 0 |
| List two pages | — | 0 bytes | 0 |
| Read a Raw range | 4,096 | 88,856 bytes in one read | 88,856 |
| Read a Zstandard range | 96 | 74 bytes in one read | 74 |
| Repeat the same Raw range | 4,096 | 0 bytes | 0 |
| Open an 8 GiB sparse archive | — | 485,054 bytes in four reads | 0 |
| Read beyond 6 GiB in the sparse archive | 16 | 1,046,431 bytes in one read | 1,046,431 |

The values count bytes returned to the worker by `Blob.slice`. The worker reads a complete chunk to verify it even if the requested range covers only part of it. The mixed fixture used 100 Raw and four Zstandard chunks. Returned ranges matched the native CLI and the synthetic original. Compression and device caches affect timing, so this test set no timing target.

The reader opened the Preview reference fixture and passed an original-byte read and full verification. It rejected out-of-range reads, reads over the limit, invalid headers, and corrupt DATA. The 8 GiB fixture exceeded the full-verification size limit and was rejected without further reads. The Wasm binary was 534,280 bytes, or 206,636 bytes with `gzip -n`.

## Checks and reproduction

On macOS, the Rust workspace passed formatting, all-features Clippy, the release build, and 51 default tests. The separate HTTP test that starts a local TLS environment was outside this run. The Wasm workspace passed formatting, Clippy, and a release build. The local database of 1,627 RustSec entries produced zero warnings for the 90 dependencies in the Web Reader lockfile.

Use Playwright and Chromium for the browser checks. If normal module resolution cannot find Playwright, set `PLAYWRIGHT_MODULE` to its `index.mjs`.

```sh
cargo build --workspace --release --locked
python3 tests/phase4/web_fixture.py target/release/aiarc target/phase4-web/test-fixtures
node tests/phase4/web_reader.mjs http://127.0.0.1:8765/ target/phase4-web/test-fixtures target/phase4-web/browser-report
```

For the large-file check, create the Phase 2 8 GiB fixture and append its path as the last argument. The measurements, screenshots, and Rust verification logs were retained. Their evidence ZIP has SHA-256 `c4b3d089d9d0a63e20cdca465a6bf4b71f2158f07f33290d26650aaea5c3e04b`. [Phase 2 fixture setup](phase2.en.md)

The prototype supports local, read-only access. A WebKit attempt ended before navigation because the installed WebKit build and Playwright used incompatible protocols. Safari, Firefox, and physical phones were outside verification. Remote URLs, index search, archive writes, and export remain future work.
