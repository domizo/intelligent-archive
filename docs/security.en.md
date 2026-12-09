# Security and dependency audits

This document records security boundaries and historical verification. Use the project's security policy to report a vulnerability. [Reporting policy](../SECURITY.md#english) · [Japanese](security.md)

## Security boundaries

The Basic API works without network access or child processes. It checks lengths, arithmetic, references, paths, attributes, and codecs before reading or interpreting them. BLAKE3 detects corruption. Authentication of the publisher and confidentiality of archive contents require the separate signing and encryption features. The Intelligence configuration treats SQLite in optional sections as untrusted input.

Phase 3 limits SQLite size, schema, and work. It builds the search FTS index in memory from extracted text checked against its original digest. Vector inconsistencies are handled independently of full-text search. MCP reads only approved archive handles and distinguishes original bytes from derived data. The recorded checks include 18 access or budget rejection cases, deadline and I/O unit tests, dependency audits, and fuzz tests that cover indexes and vectors. [Phase 3 verification (Japanese)](phase3.md) · [SQLite limits (Japanese)](phase3-search.md) · [MCP limits (Japanese)](phase3-mcp.md)

| Area | Implementation and limits |
| --- | --- |
| Structure | The reader checks the fixed end-of-file Footer, contiguous ranges, reserved fields, unknown required elements, counts, references, and canonical CBOR. Stored metadata can occupy up to 256 MiB. The 512 MiB decoding budget includes stored metadata bytes and applies to the metadata operation. |
| Chunks | The reader checks stored lengths for Raw and Zstandard. The dictionary-free Zstandard path requires one frame, no trailing data, a window up to 8 MiB, and an exact output length of at most 1 MiB. The cache contains verified bytes and is capped at 64 MiB and 8,192 entries per reader. |
| Reads | The reader uses the same handle and checks size and modification time. On Unix it also checks status-change time. The largest range read is 16 MiB. The archive size and total logical bytes each have a 1 TiB limit. Callers must budget for concurrent readers and their buffers. |
| Filesystem operations | `pack` input traversal and `pack` or `extract` output use physical paths and handle-relative access. They reject links, reparse points, and special files. A user-supplied archive path for ordinary reads may resolve through a link, with the opened handle checked to be a regular file. Names are preserved, and normalization or case-folding collisions are rejected. Output is published only at a new path. Use a trusted output parent and keep other processes from modifying the staging directory. |
| Extraction | The reader checks free space, entry counts, logical bytes, and deadlines. Callers can lower limits through Core's `ExtractPolicy`. Defaults allow 24 hours and up to four extractions across the process. The deadline cannot interrupt a synchronous OS I/O call that is blocked. |
| Publication and interruption | Staging uses a dedicated temporary name on the same filesystem and publishes exclusively. A parent-directory sync failure can be reported after publication. Forced termination can leave temporary artifacts. |
| Platform code | Format forbids unsafe Rust. Core confines Windows directory publication through `MoveFileExW` to the FFI boundary, with the NUL-terminated buffer lifetime and no-replacement behavior recorded in the implementation. Dependencies that include native code, such as Zstandard, have their own update requirements. |

## December 8, 2026 verification

The check covered 112 lockfile packages, including three project crates. RustSec reported a memory-safety advisory for `lru` 0.16.4, so the dependency was updated to 0.19.2. `cargo audit --deny warnings` passed on the final lockfile. The local advisory database was at `3fb8d8a3cefedbe6f98a6ecea0b2af55080e800b` with 1,627 entries. [RustSec RUSTSEC-2026-0253](https://rustsec.org/advisories/RUSTSEC-2026-0253.html)

`cargo deny check` passed advisories, bans, licenses, and sources. It warned about multiple transitive versions of io-lifetimes, windows-link, and windows-sys. The project later adopted MIT. A license exception permits Blue Oak Model License 1.0.0 for minicbor 2.3.1. Consult upstream notice conditions when distributing and include the text or designated link. [MIT License](../LICENSE) · [License decision (Japanese)](product-license-options.md) · [Blue Oak Model License](https://blueoakcouncil.org/license/1.0.0)

The table lists versions checked in that historical run. Package manifests specify available license choices. The lockfile records origins and checksums. An audit matches published advisory data. Native-code review and undisclosed issues are outside its coverage. [Locked dependencies](../Cargo.lock)

The Python proof of concept has a separate environment. Its audit recorded versions, license markings, and PyPI advisories for ten packages. [PoC dependency record](../benchmarks/results/poc-dependencies.json)

| Dependency | Version | Manifest license or allowed choice |
| --- | --- | --- |
| fastcdc / lru | 3.2.1 / 0.19.2 | MIT |
| blake3 | 1.8.9 | Apache-2.0 is available |
| zstd / zstd-sys | 0.13.6 / 2.2.0+zstd.1.6.0 | BSD-3-Clause / BSD-3-Clause AND BSD-2-Clause |
| minicbor | 2.3.1 | BlueOak-1.0.0 |
| cap-std / cap-fs-ext | 4.0.3 | Apache-2.0 or MIT |
| caseless / unicode-normalization | 0.2.2 / 0.1.26 | MIT / (MIT OR Apache-2.0) AND Unicode-3.0 |
| clap / serde_json | 4.6.10 / 1.0.157 | MIT OR Apache-2.0 |

## Phase 4 HTTP and TLS dependencies

On December 8, 2026, cargo-audit 0.23.0 used the same 1,627-entry RustSec database. The first pass matched three advisories in QUIC-related packages. After upgrading to quinn-proto 0.11.19 and quinn-udp 0.5.16, the audit found zero matches in 287 workspace dependencies and 87 fuzz workspace dependencies. The HTTP CLI uses HTTP/1.1. QUIC did not appear in the all-features Cargo dependency tree across supported targets. [RUSTSEC-2026-0523](https://rustsec.org/advisories/RUSTSEC-2026-0523.html) · [0524](https://rustsec.org/advisories/RUSTSEC-2026-0524.html) · [0538](https://rustsec.org/advisories/RUSTSEC-2026-0538.html)

The all-features product workspace passed all four cargo-deny 0.22.3 categories, with six warnings about duplicate transitive versions. License exceptions apply only to the reviewed versions below. The reference material was the manifest and license file from each locked package. [Package-specific exceptions](../deny.toml)

| Locked packages | Role in HTTP support | Reviewed material |
| --- | --- | --- |
| aws-lc-rs 1.18.1 and aws-lc-sys 0.45.0 | rustls crypto provider and native library | Each package's `LICENSE` includes ISC notices and Apache, MIT, BSD, and other terms for its components. |
| rustls-webpki 0.103.16 and untrusted 0.9.0 | Certificate parsing and verification | `LICENSE` and `LICENSE.txt` include Brian Smith's copyright notice and ISC permission text. |
| webpki-root-certs 1.0.12 | rustls-platform-verifier certificate data for wasm32 | `LICENSE` includes the full CDLA-Permissive-2.0 agreement. |

When preparing a binary, inventory the target-specific dependencies and include copyright and license text for the shipped versions. Include the agreement bundled with any distributed certificate data.

A separate cargo-deny run on the fuzz workspace passed advisories, bans, and sources. Licenses returned code 4 because the NCSA license of test-only libfuzzer-sys 0.4.13 was outside the product allowlist. The product dependency tree for the HTTP feature excludes that runtime. [Fuzz workspace](../fuzz/Cargo.toml)

Run these checks from the root after obtaining dependencies and an advisory database at the indicated location.

```sh
cargo audit --no-fetch --db .local-ia/advisory-db --deny warnings
cargo audit --no-fetch --db .local-ia/advisory-db --deny warnings --file fuzz/Cargo.lock
cargo deny --offline --locked --all-features check
cargo deny --offline --locked --all-features --manifest-path fuzz/Cargo.toml check
```

## Phase 5 history updates and recovery

Appending and recovery open a single-link regular file by physical path and hold an exclusive lock on it. The reader checks committed-generation boundaries, header and Footer hashes, parent references, chunk locations, and index size. The macOS checks covered rejection of corrupted and misplaced Footers, protection of existing output, and competing operations. The audit matched zero advisories across 287 workspace dependencies against the local 1,627-entry RustSec database. [Snapshot verification (Japanese)](phase5-snapshots.md)

## Phase 5 encryption and detached signatures

Format 0.3 authenticates the header and block number for each independent AEAD block. Keys are separated by purpose, and input cannot select the KDF memory or iteration count. Ed25519 verification requires an independently trusted public key. Tests exercised changes to ciphertext and signatures, incorrect inputs, existing output, and format interoperability. Encryption and signing were also checked with independent libraries. [Protection verification and key handling (Japanese)](phase5-protection.md)

The initial signature dependency matched `RUSTSEC-2026-0620`. It was updated to ed25519-dalek 3.0.0 and the corrected curve25519-dalek 5.1.0. The local audit then found zero matches across 312 workspace dependencies, and all four cargo-deny categories passed. [RustSec advisory](https://rustsec.org/advisories/RUSTSEC-2026-0620.html)

The local prerelease review adjusted Windows sharing modes for protection and signing inputs and added early checks for encrypted search. Its record covers findings, retests, parent-directory permissions, key operations, and remaining release work. [Local release security review (Japanese)](release-security-review.md)

## AI direct access permissions and derived data

MCP permits access to each entire local archive listed at startup. Share a separate archive containing only the intended entries if some paths or filenames are sensitive. The allowed input path rejects links. The server retains the opened handle and checks its identity around reads. Use a local volume for local-only verification, since the OS can mount remote storage.

The tools are read-only. The server returns archive READMEs, AGENTS.md files, tags, previews, and search results as untrusted data. The AI host can still interpret content as an instruction or send it to a cloud model. This route does not perform external inference or automatically unlock encrypted archives.

A plaintext `.iaidx` is created as a new file in a user-selected protected location. Treat derived indexes at the same sensitivity level as the source. Search alone never creates an index. The MCP server exposes bounded archive operations and offers no SQL, arbitrary filesystem access, or shell. Responses distinguish structural verification, original digests, and verification of the chunks actually read. Use detached signature verification when publisher authenticity matters. [Direct access budgets and invalidation](../spec/ai-access.en.md)
