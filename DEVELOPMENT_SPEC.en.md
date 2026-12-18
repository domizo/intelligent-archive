# Intelligent Archive — Development Specification

[Japanese edition](DEVELOPMENT_SPEC.md)

The [AI Direct Access Addendum (Japanese)](spec/Intelligent_Archive_AI_Direct_Access_Addendum.md) also applies to direct AI access to existing Basic archives. Tasks DA-0 through DA-4 detail §§4, 6, and 10 and share the existing wire format. [Project status (Japanese)](docs/status.md#ai-direct-access)

- Document version: 1.0 / 2026-12-08
- Audience: Codex and project developers
- Status at drafting: proposed development specification, before implementation and benchmarking
- Working name: Intelligent Archive / extension `.aiarc` / CLI `aiarc`
- Initial binary specification: experimental format 0.1. Formal compatibility guarantees begin with v1.0.

> **Primary instruction for Codex:** Use this document as the development baseline. Inspect the existing repository, then implement and verify Phase 0 (comparative evaluation) and Phase 1 (the lossless archive core) in order. Stop after reporting Phase 1 and wait for the developer's direction before starting Phase 2 or later. Advance only after the preceding phase passes. Report implementation status accurately and distinguish design, measurements, and targets.

## Contents

1. [Purpose and product definition](#1-purpose-and-product-definition)
2. [Reuse of existing technology](#2-reuse-of-existing-technology)
3. [Product requirements and priorities](#3-product-requirements-and-priorities)
4. [Architecture and repository](#4-architecture-and-repository)
5. [Phase 0 — Technical evaluation](#5-phase-0--technical-evaluation)
6. [Phase 1 — Core and file format](#6-phase-1--core-and-file-format)
7. [CLI and shared API](#7-cli-and-shared-api)
8. [Safety and reliability](#8-safety-and-reliability)
9. [Phase 2 — macOS and Quick Look](#9-phase-2--macos-and-quick-look)
10. [Phase 3 — AI, search, and MCP](#10-phase-3--ai-search-and-mcp)
11. [Phase 4 — Cloud and language bindings](#11-phase-4--cloud-and-language-bindings)
12. [Phase 5 — Advanced features](#12-phase-5--advanced-features)
13. [Testing and performance evaluation](#13-testing-and-performance-evaluation)
14. [Development process and completion criteria](#14-development-process-and-completion-criteria)
15. [References](#15-references)

---

## 1. Purpose and product definition

### 1.1 Vision

Develop an **Intelligent Data Container** that stores files losslessly and lets people and AI retrieve only the information they need. This goes beyond improving on ZIP compression alone.

Compressed storage is the normal working state of the data. Using an archive without extraction means avoiding an unpack of the whole archive to a regular directory. The reader still decodes and decompresses the required blocks.

### 1.2 Use cases

- Select a media archive tens of gigabytes in size in Finder, then press Space to see the file list, representative images, and a summary.
- Store multiple versions of source code together and share identical data between versions.
- Authorize Codex or another client to access an archive through MCP, search it, read individual files or ranges, and verify the source evidence.
- Distribute image generation prompts, images, tags, generation parameters, and licenses in a single file.
- Retrieve the information needed from a large cloud archive without downloading the whole archive.

### 1.3 Non-goals

- Inventing new compression or cryptographic algorithms from scratch.
- Outperforming ZIP, 7-Zip, and DwarFS in every use case from the outset.
- Guaranteeing substantial additional lossless compression of already compressed data, such as JPEG and MP4.
- Guaranteeing that every AI product can interpret the custom binary through an attachment alone.
- Implementing cloud services, billing, synchronization, FUSE, and AI inference in the initial phase.
- Fully restoring all OS-specific attributes in the initial version, including ACLs, xattrs, ADS, resource forks, and hard links.

### 1.4 Required design principles

1. **Lossless.** Preserve every original byte of a regular file. Store derived data in a separate section.
2. **Random access.** List files without decompressing original data. Process only the required blocks when reading a file or range.
3. **Modular.** Separate compression, previews, search, AI, and encryption. Archives and workflows that omit AI incur no extra AI storage or processing time.
4. **Portable.** Support copying and distributing a single file. The basic Reader works independently of cloud and AI services.
5. **Safe by default.** Treat external archives as hostile inputs. Prioritize safety over performance.
6. **Extensible.** Skip unknown optional extensions safely. Explicitly reject unsupported required features.
7. **Evidence-based.** Publish measured compression and search performance. Record failures and missed targets.
8. **Open specification.** Prepare specifications and test vectors that future independent implementations can use to read and write the format. The developer decides when to publish the source and which license to grant.

## 2. Reuse of existing technology

### 2.1 Comparable and reference technologies

| Technology | Design references | Direct reuse | Exclusions and rationale |
|---|---|---|---|
| dotRAG | AI metadata, separation of originals and embeddings, query routing, MCP | None in the initial version | A public specification and a license to reuse its implementation are separate matters. With no verified permission to reuse the implementation, use an independent implementation and avoid copying code, binaries, or specification text. |
| DwarFS | File and partial-data deduplication, block placement, caching, and grouping of similar data | Consider the MIT-covered Reader for future compatible reads | The Writer is covered by a GPL-3.0 family license. Recheck the SPDX identifier for the selected version. Keep it out of the initial Core in anticipation of commercial distribution and keep C++ dependencies out of the basic Reader. |
| Lance | Separation of blobs and attributes, selective reads, search, snapshots, and cloud-oriented structure | Consider the Apache-2.0 SDK for future dataset import and export | Lance tables manage multiple files, so they do not fit the single-file distribution container. Keep the basic Reader independent of a large data platform. |
| SQLite Archive | A database as a file container and for metadata management | SQLite / rusqlite / FTS5 | SQLAR's one-row-per-file design and Deflate compression make chunk deduplication and the custom container difficult to represent. |

Use these technologies as design references. Recheck licenses against the exact upstream tags, distributions, and dependencies selected for use. The GPL allows commercial use. The initial dependency set excludes GPL components to avoid their redistribution obligations.

### 2.2 Recommended libraries

| Area | Candidates | Phase | Considerations |
|---|---|---|---|
| Compression | `zstd` | P0/P1 | Use Zstandard frames and allow Raw storage. |
| Chunking | `fastcdc` | P0/P1 | Use variable-length chunks. Keep changes to the splitting algorithm independent of Reader compatibility. |
| Hashing | `blake3` | P0/P1 | Check the integrity of originals, chunks, and metadata. Signatures and encryption have separate roles. |
| Parallelism | `rayon` or similar | P0/P1 | Cap memory and concurrency. Introduce it based on measurements. |
| Errors | `thiserror` / `anyhow` | P0/P1 | Use typed errors in Core and add context in the CLI. |
| CLI / JSON | `clap` / `serde` / `serde_json` | P0/P1 | Separate machine-readable and human-readable output. |
| CBOR | `minicbor` or similar | P1 | Encode and decode explicitly according to the file specification. Keep in-memory Rust struct layouts out of the wire format. |
| SQLite | `rusqlite` / SQLite FTS5 | P0 prototype / P3 | Keep SQLite optional for the base format. Store the search database in a derived, regenerable section. |
| Cache | `lru` or similar | P1 | Bound total bytes as well as entry count. |
| Testing | `proptest`, `cargo-fuzz`, `criterion`, or similar | P0/P1 | Property testing, fuzzing, and performance measurement. |
| macOS | SwiftUI / AppKit / QuickLookUI / QuickLookThumbnailing / UniformTypeIdentifiers | P2 | Keep the boundary with the Rust Reader thin. |
| Media | `image`, ImageIO, PDFKit, AVFoundation, or similar | P2/P3 | Enforce size and time limits for untrusted files. |
| Code extraction | Tree-sitter or similar | P3 onward | Use per-language extractors and verify their licenses. |
| AI inference | ONNX Runtime / `ort` or similar | P3 | Local models are optional. Check the licenses of models and weights. |
| Vector search | Exact search in Rust, ANN candidates such as USearch | P3 onward | Begin with simple exact search for small datasets. Measure the need for ANN before adopting it. |
| MCP | Official Rust SDK `rmcp` | P3 | Start with stdio. Test Codex compatibility. |
| HTTP | `reqwest` or similar | P4 | Range requests, conditional GETs, and timeouts. |
| Python | PyO3 / maturin | P4 | Reuse the shared Reader. |
| Encryption | Audited AEAD/KDF implementations | P5 or before public distribution | Use established cryptographic implementations. |

- Use stable Rust. Choose the MSRV and dependency versions at the outset and pin them in `rust-toolchain.toml` and `Cargo.lock`.
- Disable unnecessary default features. Keep dependencies such as AI, FFmpeg, HTTP, and SQLite out of the basic CLI when it needs none of them.
- Check dependency licenses with a tool such as `cargo deny` and known vulnerabilities with a tool such as `cargo audit`. Record unavailable tools or databases.
- At this proposal stage, the format and OSS license are undecided. Obtain the developer's approval before selecting or publishing a provisional `LICENSE`, and record the decision in an ADR.

### 2.3 Components developed for this project

- Container Engine: the custom container, file and chunk references, compatibility, partial reads, and integrity.
- Universal Preview Protocol: OS-independent preview storage and retrieval API.
- AI Context Protocol: extracted information linked to originals, granularity, provenance, model metadata, and invalidation after updates.
- Intelligent Query Engine: route among metadata, full-text, and semantic search and read only needed originals.
- A consistent experience across the SDKs, CLI, macOS app, and MCP tools.

Reuse existing implementations of compression, hashing, full-text search, embedding inference, and cryptographic primitives. The custom work is the container design and integration.

## 3. Product requirements and priorities

| ID | Requirement | Priority | Phase |
|---|---|---|---|
| R01 | Lossless storage of regular files, empty files, and empty directories | MUST | P1 |
| R02 | Zstd and Raw storage, exact-data deduplication, FastCDC | MUST | P1 |
| R03 | File listing, attributes, individual files, and range reads | MUST | P1 |
| R04 | Creation, inspection, selective extraction, and verification through the CLI | MUST | P1 |
| R05 | Safe Reader and Writer, extraction limits, rejection of corrupt or malformed archives | MUST | P1 |
| R06 | Core CI on macOS arm64, Linux x86_64, and Windows x86_64 | MUST | P1 |
| R07 | Finder Quick Look, thumbnails, and the macOS app | MUST | P2 |
| R08 | Structured previews and viewing images, documents, and code | MUST | P2/P3 |
| R09 | Extracted text, provenance, SQLite FTS5, and Japanese and English search | MUST | P3 |
| R10 | Selective reads, search, pagination, and budgets through MCP | MUST | P3 |
| R11 | Local embeddings, semantic search, and hybrid search | SHOULD | P3 |
| R12 | HTTP Range and remote reads | SHOULD | P4 |
| R13 | Python SDK, Windows GUI, and Web Reader | SHOULD | P4 onward |
| R14 | Snapshots, incremental updates, delta synchronization, and compaction | SHOULD | P5 |
| R15 | AEAD encryption, signatures, and encrypted search data | SHOULD (required for confidential data) | P5 / before public distribution |
| R16 | Multimodal semantic search across images, video, audio, and 3D assets | COULD | P5 onward |
| R17 | Mounting, Lance import and export, and DwarFS Reader compatibility | COULD | P5 onward |

MUST requirements gate completion of their phase. SHOULD and COULD items can be deferred and must be identified in the report. The original implementation assignment covers P0 and P1.

### 3.1 Feature profiles

All profiles share the same extension and container. Each adds only its selected sections.

| Profile | Originals and metadata | Previews | AI and search |
|---|---|---|---|
| Basic | Required | None | None |
| Preview | Required | Included | None |
| Intelligence | Required | Optional | Extracted text and search, with optional embeddings |

Compression levels (`fast`, `balanced`, `high`) are independent of the profile. Encryption is another independent option, with CLI support deferred until its specification is defined. An unsupported profile or feature explicitly returns an error.

## 4. Architecture and repository

### 4.1 Overview

```mermaid
flowchart TD
  CLI[CLI] --> API[Core API]
  MAC[macOS / Quick Look] --> FFI[Swift FFI]
  FFI --> API
  MCP[MCP Server] --> QUERY[Query / Context]
  PY[Python / Web] --> API
  QUERY --> API
  QUERY --> INDEX[Optional FTS5 / Vector Index]
  PREVIEW[Preview Extractors] --> API
  API --> FORMAT[Container / Metadata / Chunk Map]
  FORMAT --> CODEC[Zstd / Raw / BLAKE3]
  FORMAT --> STORAGE[ReadAt / Local / HTTP Range]
  STORAGE --> ARCHIVE[Single .aiarc file]
```

Keep dependencies unidirectional. Share compression and file parsing across the CLI, Swift, and MCP. The basic Reader works offline and requires no AI models.

### 4.2 Recommended monorepo layout

Add components when required.

```text
intelligent-archive/
├── README.md
├── DEVELOPMENT_SPEC.md          # Original development specification
├── AGENTS.md                    # Brief development rules, commands, current phase
├── Cargo.toml                   # Rust workspace
├── Cargo.lock
├── rust-toolchain.toml
├── docs/
│   ├── architecture.md
│   ├── status.md                # Public implementation and verification status
│   ├── decisions/               # ADRs
│   └── security.md
├── spec/
│   ├── format-0.1.md            # Canonical byte specification
│   ├── test-vectors/            # Fixed fixtures and expected results
│   ├── preview.md               # P2
│   └── ai-context.md            # P3
├── crates/
│   ├── aiarc-format/            # Binary specification, parser, metadata
│   ├── aiarc-core/              # pack / read / extract / verify / chunking
│   ├── aiarc-cli/               # aiarc
│   ├── aiarc-ffi/               # P2: C ABI
│   ├── aiarc-preview/           # P2
│   ├── aiarc-search/            # P3
│   ├── aiarc-context/           # P3
│   ├── aiarc-mcp/               # P3
│   └── aiarc-storage-http/      # P4
├── apps/
│   └── macos/                   # P2: app + extensions
├── bindings/                    # P4
├── experiments/                 # P0 experiments separate from the formal format
├── benchmarks/
│   ├── README.md
│   ├── scripts/
│   └── results/
├── tests/                       # Cross-component tests
├── fuzz/
└── .github/workflows/           # CI
```

This is a target layout. P0 and P1 avoid placeholder crates and features. Start P1 with three crates and split chunking, compression, I/O, and security into modules within Core. Extract modules into crates when implementation needs warrant it.

### 4.3 Data access abstraction

```rust
// Proposed API. Adjust error types and lifetimes to suit the implementation.
pub trait ReadAt: Send + Sync {
    fn len(&self) -> Result<u64, ArchiveError>;
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<(), ArchiveError>;
}
```

- P1 provides a local implementation and in-memory and instrumented test implementations. Avoid contention over a shared seek cursor.
- In P4, put the asynchronous HTTP backend behind a separate boundary. Keep blocking synchronous calls off the async executor.
- Preserve the Reader's input identity and return an error on detected input changes. Local reads do not fully prevent concurrent mutations. Require cloud version pinning, such as a strong ETag.

## 5. Phase 0 — Technical evaluation

### 5.1 Work

1. Check the working directory, existing specifications, Git status, Rust toolchain, OS, CPU, and free disk space. Preserve the user's existing changes.
2. Build an internal SQLite proof of concept. Test file listing, the chunk table, file-to-chunk relationships, reconstruction, and individual retrieval. Use an extension such as `.aiarc-poc` that the formal Reader rejects. SQLite serves as a database-file experiment separate from the product format.
3. Compare isolated operations with Zstd, Raw, FastCDC, and BLAKE3. Extract code that P1 will reuse into regular Rust modules.
4. Compare datasets with and without duplication, precompressed files, and many small files.
5. Measure ZIP (Deflate), tar.zst, 7-Zip, DwarFS, and dotRAG if available. Check binaries and terms of use, and record unavailable comparisons as unmeasured. Keep estimates separate from measurements.
6. Measure chunk sizes, compression levels, memory usage, and read amplification. Record the chosen values in an ADR.

### 5.2 Initial experiment settings

| Parameter | Baseline | Other values to compare |
|---|---|---|
| FastCDC min/avg/max | 64/256/1024 KiB | 16/64/256 and 256/1024/4096 KiB (PoC only) |
| Zstd level | 3 | 1 / 3 / 9 / 15 |
| Chunk identity | 256-bit BLAKE3 | Compare exact-file matching, fixed-size splitting, and CDC |
| Raw selection | Use Raw when the compressed result is at least as large as the original | Evaluate CPU-saving optimizations through measurement |
| Parallelism | Automatic with a cap | 1 / 2 / 4 / 8, as the environment permits |

P1 format 0.1 limits each chunk to 1 MiB. If the PoC shows that another limit is necessary, update the specification, ADR, and tests together and obtain approval before changing the limit.

### 5.3 Deliverables and completion criteria

- A reproducible PoC under `experiments/` and sample generation with fixed seeds.
- `benchmarks/README.md`, commands, environment details, measurements (CSV/JSON), and comparisons (Markdown).
- Every restored regular file matches the input BLAKE3 digest. Empty files and directories are preserved.
- Instrumented I/O confirms that reads work without extracting all originals.
- An ADR records safety, chosen settings, open issues, and competitors that could not be measured.
- Measure at least ZIP and tar.zst on the same dataset. When they are unavailable, report setup instructions and blockers. Start P1 after meeting the safety and lossless reconstruction gates. Document missed performance targets with measurements and improvement plans and carry them into P1 as appropriate.

## 6. Phase 1 — Core and file format

### 6.1 Approach

P1 implements the Basic profile in the custom binary container. Compatibility with the SQLite PoC is outside P1. Experimental format 0.1 precedes the formal v1.0 format. The values below are starting points. When P0 results justify a change, update the specification, ADR, and test vectors and report the reason.

- Use a single file for each read-only, committed archive.
- Generate the complete file before publishing it. Defer in-place updates of existing archives until P5.
- Keep the Header minimal. The Footer at the end locates the most recent Section Directory.
- Store the main metadata in CBOR and keep SQLite optional. Starting in P3, SQLite search databases are derived data.
- Store original chunks as independent Zstd frames or Raw blocks. Each chunk can be reconstructed independently.

### 6.2 Physical layout (0.1 proposal)

```text
[Fixed Header: 64 B]
[DATA: unique stored chunks]
[METADATA: CBOR manifest and chunk table]
[Optional sections in later versions]
[Section Directory]
[Fixed Footer: 96 B]
```

Future versions may place a Quick Access Manifest or representative previews near the beginning. Locate sections through the directory. The P1 Writer emits DATA followed by METADATA. The Reader looks up section locations and types in the directory. Define a unique type ID and a specification before adding a P2 or later extension.

#### Common rules

- Fixed-width numeric fields are little-endian. All integer offsets are absolute from the beginning of the file and have type `u64`.
- Directory ranges use half-open intervals `[offset, offset+length)`.
- Encode and validate bytes explicitly. Keep raw Rust `repr(C)` struct serialization out of the format.
- The Writer zeros reserved fields. The Reader rejects nonzero reserved fields until a future version defines them.
- Use checked addition, multiplication, and conversion to `usize` throughout. Validate file sizes, limits, and reference ranges before allocation or reads.
- The 0.1 Reader accepts only major=0, minor=1. Define rules for extending compatibility before public v1.

#### Header: 64 bytes

| Offset | Size | Type | Contents |
|---:|---:|---|---|
| 0 | 8 | bytes | Magic `41 49 41 52 43 0D 0A 1A` (AIARC + CR LF SUB) |
| 8 | 2 | u16 | Major = 0 |
| 10 | 2 | u16 | Minor = 1 |
| 12 | 4 | u32 | Header length = 64 |
| 16 | 8 | u64 | Required feature flags; P1 = 0 |
| 24 | 8 | u64 | Optional feature flags; P1 = 0 |
| 32 | 32 | bytes | Reserved = zero |

Reject unknown required flags. Evaluate unknown optional flags against the associated sections' required or optional attributes and versions. The presence of an unknown optional flag alone is permissible. Register flag IDs in the specification as they are introduced.

#### Footer: 96 bytes

| Offset | Size | Type | Contents |
|---:|---:|---|---|
| 0 | 8 | bytes | ASCII `AIARCFTR` |
| 8 | 2 | u16 | Major = 0 |
| 10 | 2 | u16 | Minor = 1 |
| 12 | 4 | u32 | Footer length = 96 |
| 16 | 8 | u64 | Section Directory offset |
| 24 | 8 | u64 | Section Directory length |
| 32 | 8 | u64 | Archive total length, matching the actual file length |
| 40 | 8 | u64 | Generation = 1 (fixed in P1) |
| 48 | 32 | bytes | BLAKE3 of the exact stored Section Directory bytes |
| 80 | 16 | bytes | Reserved = zero |

The P1 Reader always reads the last 96 bytes and validates agreement with the Header version, total length, directory location, and directory hash. The directory ends immediately before the Footer. Reject trailing bytes, incomplete writes, and truncation. Automatic recovery to a prior Footer is a separate P5 specification.

#### Section Directory

- First 8 bytes: `entry_count: u32`, `reserved: u32 = 0`.
- Each following record occupies 64 bytes: `type_id: u32`, `flags: u32`, `offset: u64`, `length: u64`, `stored_digest: [u8;32]`, `reserved: [u8;8]`.
- Validate `length == 8 + entry_count * 64` with checked arithmetic. Limit the directory to 1024 records (normally two in P1).
- `flags bit0 = REQUIRED`, `bit1 = CHUNK_VERIFIED`. Other bits are undefined in P1. Reject unsupported flags on known types. Skip unknown optional types only with flags=0. Reject unknown flags or an unknown type marked `CHUNK_VERIFIED` because its verification procedure is undefined. Report optional sections skipped by `inspect`.
- `type_id=1 DATA`, flags=3 (`REQUIRED|CHUNK_VERIFIED`). Set `stored_digest` to zero. Verify DATA integrity using the digest of each chunk's original bytes.
- `type_id=2 METADATA`, flags=1. The stored digest is the BLAKE3 of the stored CBOR bytes.
- Require exactly one DATA and one METADATA section. Reject duplicate type IDs and unknown required types. Unknown optional types can be skipped after validating the stored range. `verify --full` also checks their stored digests by streaming. Report that check as a stored-byte integrity check only.
- Order entries by ascending physical offset. Sections cover the range from the end of the Header to the beginning of the Directory without gaps or overlap. Only DATA may have length zero, for example in an empty archive. Equal offsets are allowed only when empty DATA directly precedes the next section.
- Reject overlap with the Header, Directory, or Footer, out-of-bounds values, values representing negative offsets or lengths, and arithmetic overflow.
- Hashes detect accidental damage. Authentication against a party who can recompute hashes requires a separate mechanism.

#### METADATA: CBOR (schema version 1)

Use CBOR byte strings for raw digest bytes and UTF-8 for text. Validate integer ranges. Use definite-length arrays to specify field order. Exclude tags, floating-point values, and indefinite-length items. Validate against the specification, including checks for non-minimal integer representations, duplicate keys, and trailing data. The initial schema uses no maps. The Writer produces definite-length CBOR with shortest representations, and the Reader accepts only valid representations under the specification. Keep implementation-specific implicit fields out of the schema.

```text
metadata = [schema_version=1, files, chunks]
files    = [file_record, ...]
chunks   = [chunk_record, ...]

file_record = [
  id: u64,                         # 1..N in file table order
  path: UTF-8 text,                # canonical relative path
  kind: u8,                        # 0 = regular file, 1 = directory
  size: u64,                       # 0 for directories
  mode: u16 or null,               # POSIX permission bits 0..0777, without special bits
  mtime_sec: i64 or null,          # Unix UTC seconds
  mtime_nsec: u32 or null,         # 0..999999999, null iff seconds are null
  content_digest: bytes32 or null, # BLAKE3 for regular files only
  chunk_ids: [u64, ...]            # concatenate from the start of the original in order
]

chunk_record = [
  id: u64,                         # 1..N in chunk table order
  digest: bytes32,                 # BLAKE3 of uncompressed bytes
  raw_len: u32,                    # 1..1048576
  stored_offset: u64,              # absolute offset within DATA
  stored_len: u32,                  # 1..raw_len
  codec_id: u8                     # 0=Raw, 1=Zstandard single frame
]
```

- Sort `files` lexicographically by UTF-8 path bytes. Assign consecutive IDs in table order. Reject duplicate paths and file-directory collisions. Omit a record for the archive root. Every non-root parent directory must have a directory record.
- Assign consecutive IDs to `chunks` in DATA's physical order. Their ranges cover all DATA with no gaps or overlap. Reuse the same ID for a duplicate chunk. P1 prohibits unreferenced chunks.
- A directory has size=0, digest=null, and empty chunk IDs. An empty regular file has size=0, BLAKE3(empty), and empty chunk IDs. A regular file's size equals the sum of the referenced chunks' raw lengths.
- Raw requires `stored_len == raw_len`. The Writer uses Zstd only when `stored_len < raw_len`. The Reader requires a single dictionary-free frame, exact output length, and no trailing data. Reject unknown codecs as unsupported features.
- MIME type is optional for P1. Define it as extension information in P2. Keep inferred MIME information separate from canonical P1 metadata.
- The file record's array holds the initial equivalent of `file_chunks`. The Reader calculates cumulative offsets for range reads. If random access to very large files calls for it, add pagination or indexing in a subsequent specification.
- P5 defines root hashes, signatures, encryption, and version references. Keep undefined data out of reserved fields.

> This byte layout is a proposal for an independent format. In P1, record the canonical byte specification in `spec/format-0.1.md` and create fixed test vectors and a small independent inspection tool. Update the format specification and the code together. [Format 0.1 in English](spec/format-0.1.en.md) · [Canonical Japanese edition](spec/format-0.1.md)

### 6.3 Writer behavior

```mermaid
flowchart TD
  A[Check input directory] --> B[Walk files in stable order]
  B --> C[Stream regular file]
  C --> D[FastCDC / BLAKE3]
  D --> E{Known chunk?}
  E -->|Yes| F[Reference existing ID]
  E -->|No| G[Compress with Zstd and select codec]
  G --> H[Write to DATA]
  H --> I[Add chunk reference]
  F --> I
  I --> J{Next chunk or file?}
  J -->|Yes| C
  J -->|No| K[CBOR Metadata / Directory / Footer]
  K --> L[Flush, sync, and validate]
  L --> M[Publish completed file]
```

Steps C and D use streaming buffers. Avoid unnecessary buffers and cap both total bytes and concurrent compression operations.

1. P1 `pack` takes one input directory and makes its contents the archive root. Individual file inputs and multiple inputs are future API extensions. Resolve and check the input root and output paths. Keep the output outside the input tree.
2. Accept only regular files and directories by default. Reject symlinks, reparse points, devices, FIFOs, sockets, and similar entries without following them. Store a hard link like a regular file, without its link relationship.
3. Compute BLAKE3 for files and chunks. Stream file data so that a whole file need not fit in RAM. Record the FastCDC crate version, configuration, and streaming boundaries. Reset CDC at each file boundary in the initial version.
4. Identify deduplication candidates by digest and raw length. Check byte identity even when both match, reconstructing an existing chunk for comparison where necessary. Treat any discrepancy as a hash collision or corruption and fail safely. Cache to reduce comparison cost.
5. Compress unique chunks with Zstd and use Raw when compression fails to reduce the size. Add a fast skip for precompressed formats only when P0 measurements show a benefit. An extension alone is insufficient evidence that data cannot compress further.
6. Write each chunk to DATA and record its location, length, and references. The initial chunk order follows file and chunk traversal. Preserve that storage order with parallel processing.
7. Check attributes through the same open file handle before and after reading. Fail when the file appears to have changed. Document the limits of this check when another process writes to the file.
8. Create the output in a dedicated temporary file on the destination filesystem. Flush and sync the completed file, reopen it, and validate the structure. Publish atomically with no clobber. P1 disallows overwriting existing files and preserves them on abnormal termination. Sync the parent directory on supported systems and document differences in crash durability.
9. Preserve original bytes even when compression is poor. A failure leaves no result presented as successful. Clean up temporary files where possible.

### 6.4 Reader behavior

- `open` reads and validates only the necessary Header, Footer, Directory, and METADATA. It skips the DATA scan. Document that P1 reads all METADATA and that metadata pagination is future work.
- `list` and `stat` use metadata alone. Listing supports a result limit and a cursor.
- `read_range` resolves the path, validates a range within the file, identifies the required chunk references, reads their stored DATA, decompresses and verifies them against BLAKE3, and returns only the requested bytes. Zero length returns an empty result. Reject out-of-bounds ranges and directories. Check `offset + length`.
- `read_file` uses the writer-based streaming API for large files. Cap the convenient API that loads a whole file into a Vec. Check a file's content digest on a complete copy. A partial read verifies the chunks it touched.
- `verify --structure` validates the Header, Directory, and METADATA. Whole-original verification requires the full mode.
- `verify --full` decompresses and verifies every unique chunk, checks the ordered reconstruction digest of every regular file, and verifies stored hashes of optional sections. Use a cache to reduce duplicate reads and calculate BLAKE3 for each file independently.
- `extract` safely restores the selected files and directories to a new output directory (§8).
- Bound the cache, insert a chunk only after verification, and prevent mixing cache entries from different archives.

### 6.5 Resource limits (initial P1 values)

These are conservative provisional values. Adjust them using P0 measurements and threat analysis. Distinguish format limits from runtime policy limits.

| Parameter | Initial policy |
|---|---|
| Maximum file path | 4096 UTF-8 bytes total, 255 bytes per component, 128 components |
| Maximum file and directory count | 1,000,000 |
| Maximum unique chunk count | 2,000,000 |
| Maximum total chunk references | 4,000,000 |
| Maximum stored METADATA length | 256 MiB |
| Maximum original chunk length | 1 MiB (format limit) |
| Maximum Zstd window | 8 MiB (validate and enforce in the initial profile) |
| Single `read_range` request | 16 MiB. Use the streaming API for larger reads. |
| Decompressed chunk cache | About 64 MiB across all concurrent access |
| Maximum local Core archive length | 1 TiB (initial policy, with verification up to the 100 GB class) |
| Total logical size and total extracted size | 1 TiB each (initial policy). Also check free space and user settings when extracting. |

- Apply an additional memory budget for decoded metadata, even when item counts and lengths are within limits. Start around 512 MiB and lower it if needed. Never pass an untrusted CBOR array length to an unbounded `Vec::with_capacity` call.
- High deduplication ratios also occur in legitimate data. Use logical size, request size, time, memory, and output budgets to decide whether to accept it.
- When configuration raises a limit, continue checking the format limit, integer ranges, memory, and execution time. Quick Look and MCP have separate, stricter policies.

### 6.6 File names and attributes

- Require UTF-8 input paths. Archive paths are relative and use `/` as the separator. Reject empty paths, `.`, `..`, leading, repeated, or trailing `/`, backslashes, NUL, and control characters.
- The portable policy rejects characters unsafe on Windows (`:`, `<`, `>`, `"`, `|`, `?`, `*`), trailing spaces or periods, and reserved device names, including extensions or OS-specific alternate spellings.
- Preserve Unicode spelling. Reject paths that collide under Unicode normalization or case folding. OS rules differ, so also require exclusive creation and collision detection at the actual extraction destination.
- P1 guarantees exact regular-file bytes, explicit file names, and empty directories. Store mode and mtime when available, restore permissions within the safe range, and warn about differences in time precision or unsupported attributes. Omit setuid, setgid, and similar special bits.
- xattrs, ACLs, ADS, resource forks, owners, creation times, hard-link topology, and sparse attributes are outside the guarantee. Full preservation of such metadata requires a separate specification.

## 7. CLI and shared API

### 7.1 Required Phase 1 CLI

```bash
# During development, the commands can also use cargo run -p aiarc-cli -- ...
aiarc pack ./source --output project.aiarc --compression balanced
aiarc inspect project.aiarc --json
aiarc list project.aiarc --limit 100 --json
aiarc list project.aiarc --prefix assets/ --limit 100
aiarc read project.aiarc --path docs/README.md --offset 0 --length 4096 > excerpt.bin
aiarc extract project.aiarc --output ./restored
aiarc extract project.aiarc --path docs/README.md --output ./selected
aiarc verify project.aiarc --structure
aiarc verify project.aiarc --full --json
```

- `pack` uses `fast=1`, `balanced=3`, and `high=15`. P0 may change them with an ADR. Fail if the output exists. Show only implemented features in the help text.
- `inspect` displays format version, logical size, data size, archive size, entry count, unique chunks, codec statistics, flags, and warnings. Distinguish `size_fraction = archive size / logical size`, `compression_ratio = logical size / archive size`, and `saving = 1 - size_fraction`. Return null for all three when the logical size is zero.
- `list` filters prefixes on canonical path component boundaries. Normalize input such as `assets/` as a directory prefix. Support `--limit` and a cursor for the next page, such as `--after`. JSON includes `schema_version`, `entries`, and `next_cursor`. The default page contains up to 100 entries and the maximum is 1000. Follow the format's sort order.
- `read` writes raw bytes to stdout and logs to stderr. Specify `--offset` and `--length` together or omit both. Omitting them streams the entire file. Zero bytes is a valid result. A range request is subject to limits. A verification failure exits nonzero. Document that bytes already sent to stdout cannot be retracted.
- `extract` accepts multiple `--path` arguments. A directory selection includes its descendants. Require a nonexistent output directory and preserve existing files, even when they share a name with an original.
- `verify` documents `--structure` as the default. The `--structure` and `--full` options are mutually exclusive. Reserve claims of full original verification for the full mode.
- Document exit statuses in the README: 0 success, 2 invalid arguments, 3 corruption or invalid format, 4 unsupported format or feature, 5 I/O or permissions, 6 resource limits, 7 output collision or safety policy rejection, and 1 other errors. Document success and error schemas for machine-readable output. Keep logs out of binary streams.

### 7.2 Shared API (conceptual)

```rust
pub struct ArchiveReader<R: ReadAt> { /* private */ }
pub struct PackOptions { /* compression, limits, workers */ }
pub struct ReadLimits { /* validated policy */ }

// Finalize return values, names, and lifetimes in design review.
ArchiveReader::open(source, limits)?;
reader.inspect()?;
reader.list(query)?;
reader.stat(path)?;
reader.read_range(path, offset, length)?;
reader.copy_file_to(path, &mut sink)?;
reader.verify(mode)?;
reader.extract(selection, output, policy)?;
pack_directory(input, output, options)?;
```

Core returns typed errors identifying the error kind and relevant paths, sections, or chunks, and leaves `println!` and process exit to callers. Keep confidential content and personal host paths out of unnecessary logs.

## 8. Safety and reliability

### 8.1 Threat model

- Hostile archives with forged headers, huge offsets, false sizes, corrupt Zstd or CBOR, and malicious paths or metadata.
- Writes outside the destination, writes through symlinks that replace existing files, and decompression bombs.
- Parser attacks through external images, PDFs, videos, and SQL databases.
- Instructions embedded in AI context, unauthorized disclosure, and MCP privilege violations.
- Incomplete output after interruptions or crashes, and replacement of cloud objects during reads.

### 8.2 Mandatory P1 mitigations

1. Treat all external inputs as untrusted. Check arithmetic, types, sizes, bounds, references, and encoding. Reject invalid input without panics, infinite loops, or unbounded allocation.
2. Enforce `raw_len`, `stored_len`, and Zstd window limits before decompressing. Require a strict single frame, stop output at the limit, and check that actual and declared sizes agree. Treat large declared sizes as untrusted.
3. Extract into a new private staging directory. Create only regular files and directories from verified paths. Use exclusive file creation and avoid existing symlinks, reparse points, and races at the destination. On supported systems use safe primitives such as handle-relative and no-follow operations. Explicitly restrict extraction on systems where safe publication cannot be implemented.
4. Require the user to choose a trusted destination parent and check it before writing. Document the limits when another process can modify the staging directory. After verifying all selected files, publish to a new directory with no clobber. On failure, preserve existing files.
5. Limit extracted bytes, entry counts, disk usage, time, and concurrency. Prevent recursive symlinks and self-inclusion. Keep automatic execution of input files disabled.
6. Keep file contents, AI prompts, API keys, and similar values out of logs. P1 Core requires no network access.
7. Distinguish integrity from authenticity when using SHA or BLAKE3. P1's unsigned, unencrypted archives are unsuitable for confidential storage.
8. Prefer safe Rust in Core. Restrict `unsafe` to FFI or OS-specific code and document the rationale, invariants, and tests.

### 8.3 Future mitigations for derived data

- Disable scripts and external resources in HTML previews. Limit media and PDF dimensions, page counts, time, and memory. Isolate high-risk processing in a separate process.
- Treat derived SQLite databases as untrusted. Open them read-only with defensive settings and `trusted_schema=OFF`, disable extension loading, allow only fixed SQL, block unneeded features such as `ATTACH`, and limit SQL size, results, step counts, and memory. Validate the expected schema and integrity, and isolate processing when needed. Configuration is one part of the defense.
- Preserve basic archive reads if a derived database is corrupt or unsupported. Report search unavailability and whether rebuilding the index is possible.
- Limit MCP to approved archives and prohibit arbitrary paths, URLs, SQL, and shell execution from client input. Treat instructions in search results as data.
- Run AI extraction and embedding generation locally by default. Require explicit opt-in, disclosure of data and costs, and secure key management before using an external API.

## 9. Phase 2 — macOS and Quick Look

### 9.1 Core requirements

- Build the macOS app with SwiftUI and AppKit. Verify on macOS arm64 hardware first. Select the minimum OS based on the Xcode and SDK in use and the required features.
- Provide file and folder drag and drop, compression profile selection, progress and cancellation, creation results and compression statistics, archive browsing, and selective extraction.
- Open archives by double-clicking in Finder. Declare their extension and UTType, using a provisional reverse-DNS identifier until the developer approves the final bundle ID.
- Bundle a Quick Look Preview Extension and Thumbnail Extension. Support the Finder Space key and document the app and extension installation required for the custom format.
- Reuse Rust Core for the UI. Swift reads through a C ABI, packaged as an XCFramework if needed. Define ownership, buffer lengths, memory release, errors, and cancellation at the FFI boundary. Contain panics on the Rust side.
- Keep Quick Look read-only. Avoid automatic heavyweight inference, whole-original extraction, and networking. Respect the sandbox and file access permissions.

### 9.2 Preview screen

```text
┌──────────────────────────────────────────────────────┐
│ Creative Assets.aiarc                                │
│ Files: 2,480   Original: 15.6 GB   Archive: 8.2 GB    │
│ [Search paths in the macOS app]                      │
├──────────────────────┬───────────────────────────────┤
│ images/              │ Selected preview              │
│ prompts/             │ Thumbnail / text / metadata    │
│ documents/           │                               │
│ assets/              │ Path, type, size, provenance   │
├──────────────────────┴───────────────────────────────┤
│ Format · profile · integrity status                  │
└──────────────────────────────────────────────────────┘
```

The numbers are illustrative. Display actual compression and integrity information from the Reader. Quick Look initially displays an overview, the first 48 entries, and a representative preview. Each time the user selects Show More, append up to 48 more entries. Check the initial directory digest for subsequent pages and maintain the same read limits. The main app provides path search and selective extraction. Path search uses metadata to match substrings of relative archive paths, including file names. [List pagination ADR (Japanese)](docs/adr/0044-quick-look-list-pagination.md) · [App search and original previews ADR (Japanese)](docs/adr/0046-macos-search-and-media.md)

Users can select supported original images, videos, or text from the app list, the app search results, or the Quick Look list. The Reader reads and verifies chunks for the selected item in memory, without writing the archive or an original file. Bound image display resolution and bytes read. Use range reads to play and seek video. Read up to the first 64 KiB of a text file and display it as plain text. Stop processing when the selection changes or the window closes. The initial overview and Finder thumbnails skip original DATA. [Original images and video ADR (Japanese)](docs/adr/0043-quick-look-original-media.md) · [Original text preview ADR (Japanese)](docs/adr/0047-macos-original-text-preview.md)

The app fits images within the available window and detail pane width and height while preserving aspect ratio. From the detail pane, any file can switch to Preview Only in the same window. Display supported originals or verified embedded previews. For other files, display the name, size, and extension when present. In Preview Only, use ← and → for the previous and next files and ↑ and ↓ for the first and last files, crossing pages in the active list or search result order. Skip folders and stop at the ends. A colored text button continues to the existing extraction destination picker for the selected item. [Window preview ADR (Japanese)](docs/adr/0048-macos-window-preview.md)

The macOS detail pane and Preview Only show pages of the selected PDF. Open Reader-verified original data in memory and enforce caps on file size, page count, and rendered resolution of the selected page. Show previous and next page controls and the current page and total count. For locked, corrupt, or over-limit PDFs, show file information or a preview error. [PDF preview ADR (Japanese)](docs/adr/0049-macos-pdf-preview.md)

### 9.3 Universal Preview Protocol (project specification)

Define previews as an optional section separate from originals. Begin with image thumbnails, text excerpts, and basic attributes per file type.

| Field | Contents |
|---|---|
| `file_id`, `source_digest` | Original's ID and BLAKE3 |
| `preview_kind`, `mime_type` | For example, thumbnail, text_excerpt, contact_sheet |
| `width`, `height` | As needed for images or similar media |
| `locator` | Page, timestamp, line range, or another location in the original |
| `generator_id`, `generator_version` | Generator and version |
| `payload_digest`, `payload_ref` | Preview digest and storage location |
| `status` | ready / unsupported / error / stale |

Limit preview count, longest edge, bytes, and generation time. Use existing formats such as JPEG and PNG. When the original changes, use the source digest to detect stale previews. Basic archives without embedded previews still list their files and allow users to select supported original images, videos, and text. If a `Quick Access Manifest` is added, check its early summary against the canonical metadata and reject the summary on mismatch. Add compatibility tests for a P1 Reader skipping optional sections it does not understand.

### 9.4 Completion criteria

- Confirm display on real hardware via the Finder Space key, Finder thumbnails, and double-clicking.
- Search relative paths in the app. Select results to display original images and text and to play and seek video. Preview the selected original PDF without extraction and switch pages within the same PDF. In Quick Look, verify additional list pages and previews of selected originals.
- Test safe display and failure for both Basic and Preview, empty files, large archives, corrupt archives, and unsupported preview formats.
- Instrument I/O to confirm that Quick Look avoids full extraction and unbounded temporary files.
- Document `xcodebuild`, app and extension placement, UTType registration, and code signing. Record unavailable hardware or signing as unverified. Obtain explicit approval before joining the Apple Developer Program, publishing on the App Store, or changing a certificate.

## 10. Phase 3 — AI, search, and MCP

### 10.1 AI Context Protocol (project specification)

Keep derived data only for files that have AI features enabled. Give AI progressively more detail and make the original available to verify results.

| Level | Information | Typical use |
|---|---|---|
| L0 | Archive overview, counts, categories, presence of derived data | Understand the collection |
| L1 | File paths, sizes, formats, tags, and attributes | Narrow the scope |
| L2 | Per-file summary (optional and derived) | Review an overview |
| L3 | Segments, search hits, and matching locations | Locate candidate evidence |
| L4 | Extracted text and structured data | Inspect detail |
| L5 | Original range or full original, within authorization and budgets | Verify the evidence |

Distinguish originals from summaries and extracted information. Attach the file path, original digest, segment ID, original location where available, extractor or model, `is_derived`, and `truncated` to every search hit. Identify when a summary served as evidence. Use null for unavailable exact source locations and avoid guessing page numbers or timestamps.

#### Context record (proposed logical schema)

```json
{
  "schema_version": 1,
  "file_id": 42,
  "source_digest": "<blake3 hex>",
  "segment_id": "seg-42-0001",
  "kind": "text_excerpt",
  "locator": {"type": "line_range", "start": 12, "end": 35},
  "extractor": {"id": "plain-text", "version": "1"},
  "model": null,
  "created_at": null,
  "language": "ja",
  "is_derived": true,
  "truncated": false,
  "text": "<extracted content>"
}
```

The JSON is illustrative. In P3, define stored section IDs, locator units and interval conventions, and the canonical CBOR, JSON, or SQLite representation in [AI Context (Japanese)](spec/ai-context.md). Invalidate embeddings and extracted text using a combination of original digest, extractor version, segmentation settings, model identifier, and preprocessing version. [Direct AI access protocol](spec/ai-access.en.md)

### 10.2 Extractors

Prioritize UTF-8 text, Markdown, JSON, and source code during early P3. Add PDF text gradually with a safe extractor. Defer Office, OCR, video transcription, 3D attributes, PSD layers, audio, and image captions. Report unhandled types as `unsupported`.

- Provide an Extractor trait for each file type. Standardize per-generator input, time, and output limits, error reporting, and provenance.
- Prefer line, paragraph, and syntax boundaries for segments. Start from an estimate of 512 tokens with a 64-token overlap, then select settings using the model tokenizer and evaluation. Measure Japanese and other languages with the tokenizer rather than reporting character counts as tokens.
- Preserve originals if extraction is unsupported or fails. Record total eligible files, successes, failures, and exclusions when building an index.
- Keep summaries optional and generate them only after opt-in. Keep originals available as the source of evidence.

### 10.3 SQLite FTS5

Store a regenerable search database in an optional section separate from the basic Reader. Maintain P1 metadata as the canonical record. Record indexed original digests, generation, schema, and tokenizer, and reject search results if these disagree with the archive.

Candidate tables include `index_info`, `text_segments`, `document_search`, `embeddings`, `preview_refs`, `provenance`, and `relationships`. Checkpoint the SQLite WAL before closing the database for distribution as a single file. Exclude `-wal` and `-shm` files. Use a bounded, isolated temporary area when materializing the database. Keep the archive format separate from SQLAR.

- Evaluate word search with a tokenizer such as unicode61 for English. Compare trigram substring matches with Japanese tokenizers. Provide a bounded literal fallback for queries under three characters or report the limitation explicitly.
- Combine text search with filters such as path, file type, and size.
- Keep SQL internal. Escape the `MATCH` syntax and apply search limits. Treat full-text search and exact-byte matching as distinct operations.
- Scan unindexed originals only on explicit request and within budget. Report coverage if only a subset was searched.

### 10.4 Vector search

- Provide a choice of local embedding models that run offline. Keep the base app usable without a bundled model.
- Record model ID, revision, dimension, dtype, metric, normalization, preprocessing, and license. Compare only vectors produced by the same model.
- Begin with exact search over normalized Float32 vectors or a similar representation for small datasets. Compare Float16, Int8, and ANN implementations such as USearch and measure Recall@k, storage size, index creation time, and search time. Reuse existing ANN implementations for early evaluations.
- Report semantic search unavailable when the embedding model cannot be obtained. Avoid querying existing vectors with a different model. Fall back to FTS or metadata search and report which route ran.

### 10.5 Intelligent Query Engine

```mermaid
flowchart TD
  Q[Query / budget / scope] --> P[Deterministic Query Planner]
  P --> M[Metadata lookup]
  P --> F[FTS / literal search]
  P --> V[Optional vector search]
  M --> R[Normalize and merge]
  F --> R
  V --> R
  R --> S[Rank / deduplicate / limit]
  S --> E[Evidence with source locators]
  E --> O[Optional read original range]
```

Allow explicit selection of `metadata`, `literal`, `fulltext`, `semantic`, and `hybrid`. Begin `auto` with rules for paths, extensions, explicit keywords, or natural language. LLM routing is optional in the initial version. Consider RRF or similar for hybrid ranking and define reproducible tie-breaking. Return the result budget, actual execution route, search scope, omissions, and estimated tokens.

### 10.6 MCP Server (official Rust SDK rmcp)

- Allowlist archives at startup, for example with `aiarc mcp serve --allow-archive /absolute/path/project.aiarc`. The initial server is local and read-only over stdio, with no network listener.
- Keep handles to authorized archives on the server and return opaque `archive_id` values. Expose no tool that accepts arbitrary host paths.
- Resolve relative paths from clients strictly inside the archive.

| Tool | Main inputs | Output and constraints |
|---|---|---|
| `list_archives` | None | Authorized archive IDs and display names only |
| `inspect_archive` | archive_id | Format, profiles, statistics, capabilities, and verification status |
| `list_files` | archive_id, prefix?, cursor?, limit? | Pagination and a maximum count |
| `get_metadata` | archive_id, file_id/path | Attributes and original digest |
| `get_summary` | archive_id, file_id? | Stored summary and derived state, or an explicit absence |
| `search` | archive_id, query, mode, filters?, top_k? | Results, evidence, route, and coverage |
| `read_text` | archive_id, file_id/path, segment_id? / cursor? | Bounded text, locator, truncation flag, and next cursor |
| `read_range` | archive_id, file_id/path, offset, length | Small byte range with explicit binary representation, length, and limit |
| `get_preview` | archive_id, file_id/path, kind? | Bounded preview tailored to client capabilities |

Return an explicit unsupported error for a mode such as `semantic` when unavailable, or fall back only with client permission. The initial MCP server excludes `extract_files`, writes, deletions, shell execution, and arbitrary URL fetching. It must treat instructions embedded in archive data in MCP responses as data.

Example limits are top_k of 50, list size of 100, 64 KiB of text per response, 256 KiB of binary per response, a timeout, and a concurrency cap. Bound total response size including Base64 expansion. Keep token budgets separate from character and byte limits. Use stderr for diagnostics and stdout only for MCP traffic.

Confirm the current Codex registration procedure in official documentation and with commands such as `codex mcp --help` in the target environment. Document tested registration, removal, and verification in the README. Obtain permission before modifying a user's global settings. Test tool schemas and permissions with MCP Inspector or a similar tool. Where possible, verify list, search, and original-range retrieval in the actual Codex application.

### 10.7 Completion criteria

- Open Basic archives without AI dependencies.
- In the Intelligence profile, verify Japanese and English FTS, original evidence from search results, stale index detection, and fallback when the index is missing or corrupt.
- Verify that metadata and full-text search still work without an AI model.
- Confirm rejection of requests for unauthorized files, oversized reads, and arbitrary host paths.
- Verify that malicious instructions inside authorized files are treated as data and that results distinguish original evidence from derived information.

## 11. Phase 4 — Cloud and language bindings

### 11.1 HTTP Range

Add a `ReadAt` backed by HTTP Range through the local Reader's abstraction. Start with reads from static objects.

1. Get total length and a strong ETag or fixed version ID. If HEAD is unavailable, consider a safe alternative such as a small range GET.
2. Fetch the Header and tail Footer, then the Directory, the necessary metadata, and the required chunks.
3. Send `Range: bytes=start-end`, converting safely from an internal half-open interval to HTTP's inclusive interval. Validate `206 Partial Content`, `Content-Range`, actual length, Content-Encoding, and conditional GET behavior.
4. Abort if the server ignores Range and returns 200, the ETag changes, or the length changes. A full-download fallback requires an explicit user request.
5. Coalesce nearby chunks, use a bounded cache, and limit concurrent connections, timeout, retries, and transfer budgets.
6. Default to HTTPS and keep credentials out of logs. Design URL and redirect allowlists, SSRF mitigations, and restrictions on private and link-local addresses. Keep arbitrary URL inputs out of the initial MCP server.

Begin with signed URLs from R2, S3, GCS, or similar services and with verifiable public objects. Keep Core vendor-independent. Obtain approval before creating public R2 buckets or GCP or AWS projects, incurring costs, or transferring data to outside services.

### 11.2 Remote search index optimization

Initially, fetch only bounded metadata or SQLite sections for search, without downloading all originals. Compare paged indexes, SQLite VFS, and a remote search API separately for on-demand access to large metadata, FTS, or ANN indexes. Opening SQLite directly at an arbitrary byte offset requires a verified mechanism.

Measure transferred bytes, range request counts, cache hit rates, latency, and failure rates. Verify that retrieving only small files transfers significantly less data than fetching the entire archive.

### 11.3 SDKs and UI

- **Python.** Use Core through PyO3 and maturin. Expose `open`, `list`, `read`, `read_range`, `verify`, and `search`.
- **Windows.** Verify CLI stability first, then evaluate a GUI such as Tauri and how it should preview archives.
- **Web.** Evaluate exposing the Rust Reader through WASM. Check the C Zstd dependencies and I/O separately. Use a compatible codec implementation if needed, and keep incompatible dependencies out of the initial Core.
- **Lance import and export.** Export images, text, embeddings, and original locators to a table. Keep Lance dependencies separate from the basic format.

## 12. Phase 5 — Advanced features

### 12.1 Incremental updates and snapshots

- Append changed chunks and write new metadata, a Directory, and a commit Footer.
- Define generation and parent commit references in a new specification. State the compatibility behavior of existing 0.1 Readers.
- Define atomic commit, fsync order, writer locking, recovery to the prior generation after interruption, and restoration when corrupted. Bound the search for old Footers and validate them strictly so that a fake Footer is rejected.
- Distinguish logical deletion from physical deletion. Explain retained historical data and the need for compaction. Establish what physical erasure can guarantee before making claims about sensitive data.
- Model S3 and R2 around their object storage semantics. Use immutable chunk objects and conditional manifest commits for cloud delta synchronization. Export to one file for distribution.

### 12.2 Encryption and signing

Implement encryption and signing in a formal release intended for confidential data or external trust. Initial format 0.1 has no such support.

- Use audited AEAD such as XChaCha20-Poly1305 or AES-256-GCM and, for passphrases, an appropriate KDF such as Argon2id. Specify nonce reuse prevention, key separation, salts, AAD, KDF limits, and key management.
- Encrypt metadata, file names, extracted text, search indexes, thumbnails, and originals by default. Explain remaining exposed data such as file length and encryption flags.
- Limit pre-encryption deduplication to the same archive to prevent cross-archive and cross-user leakage. Protect plaintext digests from unnecessary exposure.
- For signatures such as Ed25519, define the signed versions, sections, original references, and commit, and specify how to verify trusted keys. Keep signature verification distinct from hash integrity checks.
- Complete a security review, define failure behavior and key removal and handling, and pass tamper tests before claiming safety for confidential use.

### 12.3 Additional features

- Compare solid blocks for similar small files, dictionary compression, and placement of similar files, measuring the trade-off against partial-read amplification.
- Add multimodal search for video timestamps, audio, images, 3D, and PSD. Recompression of previously compressed originals must support byte-exact reconstruction. Keep lossy derivatives separate from originals.
- Evaluate read-only mounts through FUSE or similar frameworks, including OS constraints and distribution terms.
- Evaluate DwarFS Reader compatibility, Lance integration, and ZIP import and export. Renaming an unsupported file type to `.aiarc` grants no compatibility.

## 13. Testing and performance evaluation

### 13.1 Required P1 tests

| ID | Test | Passing criteria |
|---|---|---|
| T01 | Regular files, empty files, empty directories, and nesting | Matching paths and original digests, with empty entries restored |
| T02 | Duplicate files, partial duplication, and duplicate chunks | Shared references and exact original reconstruction without false deduplication |
| T03 | Mixed Raw and Zstd, and data unsuitable for compression | Matching originals, correct codec selection and statistics |
| T04 | `read_range` at boundaries, across chunks, at EOF, and with zero length | Exact expected byte slice and rejection of out-of-bounds requests |
| T05 | Instrumented ReadAt | `list` leaves DATA unread. Partial reads touch only the stored DATA ranges of referenced chunks. Document cache and concurrency conditions. |
| T06 | Corrupt Footer, Magic, Version, or Directory, truncation, and trailing bytes | Typed errors without panic |
| T07 | Forged offsets, overlapping sections, oversized lengths, arithmetic overflow, and invalid CBOR | Rejection within budget without unsafe allocation |
| T08 | Corrupt Zstd, oversized window or output, concatenated frames, trailing data, and hash mismatch | Read or verification failure without unsafe decompression |
| T09 | `../`, absolute paths, drive and UNC paths, symlinks, reparse points, reserved names, and Unicode or case collisions | No writes beyond the destination and no modification of existing data |
| T10 | Existing output, output within input, concurrent packing, and input changes | No destructive overwrite. Report detectable input changes as errors. |
| T11 | Injected I/O errors, interruptions, and exhausted storage | No publication of an incomplete file |
| T12 | Unknown required or optional sections and flags | Reject required extensions, skip eligible unknown optional sections, and validate ranges |
| T13 | Fuzz and property tests | Initial runs of Reader, Directory, CBOR, paths, range arithmetic, and compression verification have no crashes. Treat this as initial evidence. |
| T14 | Golden fixtures | Read fixed 0.1 files and match expected metadata and digests independently of Writer round trips |
| T15 | Cross-OS exchange | macOS, Linux, and Windows CLIs read one another's output, with matching regular files. Record the environments actually tested. |
| T16 | CLI JSON, stdout and stderr, and exit status | Match the documented contract |

Fuzzing tests handling of arbitrary input. Include a target that calls the parser directly. Separate short CI runs from long local runs and report environments that were not tested.

### 13.2 Benchmark datasets

| ID | Data | Purpose |
|---|---|---|
| B01 | Small text and source files | Metadata and compression speed for many files |
| B02 | Multiple versions of source, text, and assets | Partial deduplication |
| B03 | PDF, Office, JSON and JSONL, and similar files | Documents and mixed data |
| B04 | JPEG, PNG, MP4, audio, and similar files | Costs for already compressed data |
| B05 | 3D assets, textures, prompts, and images | Creative workflows |
| B06 | Fixed-seed random data, zero-filled data, exact duplicates, and shifted data | Worst and best cases |
| B07 | At least 100,000 files in the 100 GB class, when storage permits | Scale, memory, and random access |

Use public, synthetic, or authorized local data. Keep private repositories and assets off GitHub and similar services. Record size, file count, digests, and data source or generation seed. If B07 cannot run, report it as unverified and keep conclusions from smaller tests within their measured scope.

### 13.3 Fair measurement conditions

- Use the same data, hardware, filesystem, and software versions. Record comparison commands, compression settings, and thread counts.
- Use baselines such as ZIP with default Deflate and tar.zst at level 3. Compare 7-Zip, DwarFS, and dotRAG where available. Include comparisons at similar speed or size. Compare like-for-like compression outputs without charging one tool for AI features absent in the others.
- Report size and processing time separately for Basic and for Preview or Intelligence. Also report initial model downloads, indexing time, and derived-data storage separately.
- Distinguish warm and cold caches. Note when a reproducible cold cache is unavailable. Run at least three times, preferably five, and report the median and variability. Report p95 when the sample is sufficiently large.
- Measure pack, extract, full verify, list, range reads, and search separately. Verify original reconstruction for every method. State whether compression measurements include verification.
- Record original logical bytes, stored bytes, metadata bytes, index and preview bytes, bytes before and after deduplication, compression ratio, throughput, wall and CPU time, peak RSS, read amplification, random-read p50 and p95, remote bytes transferred, and request count.
- Use `compression ratio = logical bytes / archive bytes` and `saving = 1 - archive bytes / logical bytes`. For empty data, set saving and ratio to null. Express read amplification as bytes actually read relative to requested original bytes, distinguishing stored bytes and decompressed bytes.

### 13.4 Unverified performance targets

These initial targets provide evaluation criteria. Release guarantees require separate evidence.

| Item | Initial target | Assessment |
|---|---|---|
| Original reconstruction | 100% | Hard gate. BLAKE3 matches for every regular file. |
| Individual retrieval | No full extraction | Hard gate. Verify with instrumented I/O. |
| Safety | Safely reject malformed input | Hard gate. All required tests pass. |
| Compressed size | Basic aims for standard ZIP size or smaller on the target dataset | Performance target. Undeduplicated precompressed data and small files may produce larger archives. |
| Compression and extraction speed | Aim for at least 2× ZIP speed | Performance target. Evaluate per real dataset, CPU, and setting. |
| Initial Quick Look display | Target 500 ms | P2, local fixed conditions, measured to the first useful display |
| Metadata search | Target 100 ms | P3, fixed result count, warm local conditions |
| FTS | Target 300 ms | P3, fixed Japanese and English queries and result count |
| Semantic search | Target 1 second | P3, warm model. Record item count, vector dimension, and query embedding time. |
| Scale | Verify 100,000 files in the 100 GB class | Measure when the environment permits and identify unmeasured cases. |

If a performance target is missed, keep the test conditions unless a change is approved. Report bottlenecks, alternative settings, and trade-offs. Reassess the design if the product offers too little benefit over ZIP without AI.

## 14. Development process and completion criteria

### 14.1 Order of work

| Phase | Implementation | Required before proceeding |
|---|---|---|
| P0 | PoC, comparisons, selection ADR | Verify restoration and partial reads and record results and constraints |
| P1 | Format 0.1, Core, CLI, tests, CI | Satisfy the P1 gates below and report results. This concludes the initial implementation assignment. |
| P2 | macOS, Quick Look, Preview | Verify on real hardware and test missing previews and malformed input |
| P3 | Context, FTS, embeddings, MCP | Grounded search, permission and budget tests, compatibility without AI |
| P4 | HTTP Range, SDKs, required UI | Measure remote transfer and verify change detection |
| P5 | Updates, encryption, multimodal search, synchronization, and more | Individual specifications, security evaluation, and recovery tests |

### 14.2 P0 and P1 implementation tasks

Codex tracks progress using these IDs.

- [ ] P0-01: Inspect the current state, existing README, AGENTS, specifications, environment, and Git status.
- [ ] P0-02: Choose the workspace layout, minimum toolchain, and dependencies and record them in an ADR and README.
- [ ] P0-03: Implement the SQLite PoC and prototype Zstd, Raw, FastCDC, and BLAKE3.
- [ ] P0-04: Generate samples, run round trips and comparisons, and choose settings.
- [ ] P1-01: Document bytes, errors, limits, and test vectors in `spec/format-0.1.md`. [Format 0.1 in English](spec/format-0.1.en.md)
- [ ] P1-02: Implement strict Header, Footer, Directory, and CBOR parsing in `aiarc-format`.
- [ ] P1-03: Implement local and instrumented `ReadAt`, plus Reader inspection, list, and stat.
- [ ] P1-04: Implement chunks, codecs, deduplication, Writer, and atomic no-clobber publication.
- [ ] P1-05: Implement range reads, streaming, verification, and caching.
- [ ] P1-06: Implement safe selective extraction, path handling, and I/O failure handling.
- [ ] P1-07: Implement all required CLI commands and the JSON and exit status contract.
- [ ] P1-08: Run T01–T16, fuzzing, golden fixtures, and cross-OS CI.
- [ ] P1-09: Remeasure P1 performance, compare it with the PoC, and document unmet targets.
- [ ] P1-10: Review dependencies and security, document usage, report results, and list questions for the next phase.

Track completion and corresponding commits, files, and tests in the local internal status document at `docs/internal/status.md`. Summarize public implementation and verification status in the [project status (Japanese)](docs/status.md). Break down P2 and later tasks separately after reporting P1.

### 14.3 CI and quality gates

Example commands to finalize for the actual workspace layout.

```bash
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
cargo build --workspace --release --locked
# Use installed tools and record setup and commands in the README.
cargo deny check
cargo audit
# Document the fuzzing environment, including requirements such as nightly.
cargo +nightly fuzz run parse_archive -- -max_total_time=60
```

Add a feature matrix, CI for macOS, Linux, and Windows, and ABI tests from P2 onward. Record the rationale and tests for each dependency update and limit unrelated changes. Keep tests, warnings, and real verification visible when CI fails.

P1 hard gates are as follows.

- Implement and test R01–R06 and record T01–T16. If a cross-OS or fuzzing check remains unrun, report “P1 implemented, verification incomplete.”
- Match all restored regular files and implement list and range reads without decompressing all DATA.
- Handle malformed files, paths, sizes, output conflicts, and interruptions safely.
- Match the specification with its golden fixtures. Record dependency decisions, licensing, known-vulnerability checks, and unresolved items.
- Enable another developer to reproduce build, pack, list, read, extract, and verify using the README. [Command examples](docs/usage.en.md)
- Record comparative data, commands, measurements, and unmet performance targets.
- Identify unstarted P2 and P3 work explicitly. A future-feature stub cannot satisfy a completion gate.

### 14.4 Codex working rules

1. Begin with the current state and existing instructions in AGENTS.md, the README, specifications, and Git status. Report discrepancies. Preserve user code and uncommitted changes.
2. For a new project, create the Rust workspace in the working directory. For an existing project, work through appropriate changes to that project. Obtain approval before creating another repository or cloud resources.
3. The developer decides the final name, extension, UTType and bundle ID, public license, open-source publication, trademarks, billing, and cloud contracts. Use provisional values for local development and obtain approval before publishing or registering them.
4. Accompany specification changes with an ADR covering context, options, decision, impact, and verification, and with tests. Report significant specification changes, weaker safety requirements, and scope expansion and obtain approval where needed. Use judgment for minor implementation details.
5. Keep access within scope, including apps, external services, API keys, and secrets. Report authentication blockers. Keep secrets out of source, logs, and commits.
6. Make small code, test, and documentation changes. Obtain approval for history rewriting, force-pushing, deletion, publication, creating remotes, pushing, signing, and distribution. Follow existing rules and developer instructions for local commits.
7. When a command or environment is unavailable, use an available alternative and state what verifies. Report untested cases as such.
8. Record minor implementation decisions in ADRs and proceed. Stop to confirm an uncertainty that blocks implementation, new costs, reduced safety, or destructive changes to user assets.

### 14.5 Phase completion report template

```markdown
## Phase X — Implementation and verification report
- Status: Complete / Implemented, verification incomplete / Incomplete
- Requirements and task IDs:
- Changed files and key design details:
- Specification and ADR changes, rationale, and compatibility:
- Commands run and exit codes:
- Test results by OS, including run, unrun, and failed checks:
- Benchmarks, including data, conditions, measurements, and result file paths:
- Security and license checks:
- Unimplemented work, known limits, blockers, and missed performance targets:
- Items requiring the user's confirmation or approval:
- Next phase and recommended tasks:
```

### 14.6 Initial implementation assignment

Read this document and complete the following.

1. Inspect the current state and create an implementation plan, ADRs, and a progress document.
2. Implement and run Phase 0 and choose compression and chunking parameters from the data.
3. Implement Phase 1 when Phase 0 meets the safety and lossless reconstruction gates. Record any gaps in comparative evaluation and keep performance claims within measured results.
4. Run required Phase 1 tests, CI, and benchmarks and prepare the specification and README.
5. Report results using the completion template and conclude the assignment. Wait for direction before starting Phase 2 or later.

Deliver actual code, a runnable CLI, tests, and measured results. Formal release, creation of external services, and GitHub publication are outside the scope of this initial assignment.

## 15. References

These are public upstream resources. Recheck the upstream specifications and licenses against the versions chosen for implementation. The binary specification, initial parameters, and performance targets in this document are this project's proposals.

### Comparable and reference technology

- dotRAG. [Project](https://dotrag.com/) · [Format](https://github.com/todience/dotrag-releases/blob/main/FORMAT-SPEC.md)
- DwarFS. [Project](https://github.com/mhx/dwarfs) · [Format](https://github.com/mhx/dwarfs/blob/main/doc/dwarfs-format.md)
- Lance. [Format](https://lance.org/format/) · [Table format](https://lance.org/format/table/) · [Project](https://github.com/lance-format/lance)
- [SQLite Archive](https://www.sqlite.org/sqlar.html)
- [SQLite FTS5](https://www.sqlite.org/fts5.html)
- [Handling untrusted input in SQLite](https://www.sqlite.org/security.html)
- [SQLite licensing](https://www.sqlite.org/copyright.html)

### Implementation technology

- [Zstandard](https://github.com/facebook/zstd)
- [FastCDC for Rust](https://github.com/nlfiedler/fastcdc-rs)
- [BLAKE3](https://github.com/BLAKE3-team/BLAKE3)
- [CBOR (RFC 8949)](https://www.rfc-editor.org/rfc/rfc8949)
- [Apple Quick Look UI](https://developer.apple.com/documentation/quicklookui/)
- [Apple Quick Look Thumbnailing](https://developer.apple.com/documentation/quicklookthumbnailing/)
- [Apple Uniform Type Identifiers](https://developer.apple.com/documentation/uniformtypeidentifiers/)
- MCP. [Protocol](https://modelcontextprotocol.io/) · [Rust SDK](https://github.com/modelcontextprotocol/rust-sdk)
- [HTTP Range (RFC 9110)](https://www.rfc-editor.org/rfc/rfc9110.html)
- [Cloudflare R2](https://developers.cloudflare.com/r2/api/workers/workers-api-reference/)

---

## Final development decision

Integrate lossless storage, partial reads, AI context, previews, and reliability in one custom container using existing compression algorithms. Keep Core small and prioritize reuse in the early phases. Evaluate the design through implementation and measurement. Finalize the formal specification after verifying interoperability and safety.
