# AI Direct Access v1

The same `ArchiveReader<R: ReadAt>` opens Basic 0.1, Preview and Intelligence containers in the 0.1 format. Existing archives need no additional sections, recompression or model setup. Use the existing CLI commands to work with 0.2 snapshots and 0.3 encrypted containers. The direct-access MCP server does not convert or unlock them automatically. [Additional specification (Japanese)](Intelligent_Archive_AI_Direct_Access_Addendum.md) · [Context storage format (Japanese)](ai-context.md)

## Discovery and identifiers

At L0, `get_bootstrap` returns `schema_version: 1`, archive-wide counts and logical size, the BLAKE3 digests of the verified Directory and METADATA, available capabilities, index state and representative paths that actually exist. It does not automatically include source content. Generation is 1 for format 0.1. The `index_status` is `missing` on a new Basic archive, `not_loaded` for an unchecked embedded index and `ready` after validation. The `fulltext_search` capability reflects verified availability. The original 0.1 format limits total logical size to 1 TiB. IDs, sizes and offsets fit in JavaScript safe integers. When a timestamp or optional flags exceed that range, the corresponding AI fields use decimal strings.

MCP assigns each `archive_id` when the server starts. CLI Bootstrap identifies its single input as `local`. An ID cannot serve as a filename or access permission. Specify exactly one of `file_id` and an archive-internal `path`. The interface offers no operation for exploring host files.

## API and tools

| Operation | Contract |
|---|---|
| `list_archives`, `inspect_archive` | Display names and IDs of allowed archives, structural information and I/O at open. |
| `get_bootstrap`, `get_context` | L0 Bootstrap, L1 listing or attributes, L2 stored summary, L3 search, L4 original UTF-8, L5 original byte range. Pass `level` as a string from `L0` to `L5`. |
| `list_files`, `get_metadata` | L1 reads attributes and digests from metadata. A `list_files` page contains at most 100 entries. Use the returned `next_cursor` with the same archive and prefix. Start at the beginning after expiry or a server restart. |
| `search` | Accepts `query`, `mode`, `filters`, `top_k`, `allow_scan` and `allow_fallback`. Filters include `prefix`, `extension`, `min_size` and `max_size`. Results have `next_cursor=null`. Narrow the search and retry if it was cut short. |
| `read_text` | The original-text view accepts `offset` and `max_bytes` (defaults 0 and 4 KiB). It returns complete UTF-8 characters in `text` and a `next_offset` for continuation, preserving BOMs and line endings. It rejects invalid UTF-8, an offset inside a character and binary control characters. A budget too small for the next character is an error. Stored indexed text retains the `segment_id`, `cursor` and `limit` interface. |
| `read_range` | Strictly checks the half-open interval given by `offset` and `length` and returns Base64 in `data`. A zero-length read at EOF is valid. Directories, negative values, addition overflow and out-of-bounds ranges are rejected. |
| `get_summary`, `get_preview` | Return the stored derivative or a status indicating that it was not stored. |

Obtain the MCP input JSON Schemas from `tools/list`. At runtime, `read_text` also rejects mixing `offset` or `max_bytes` with derived-text selectors `segment_id` or `cursor`, and specifying both `limit` and `max_bytes`. L4 of `get_context` takes the original-view arguments. Ordinary responses carry JSON in `structuredContent` and the compatibility field `content[0].text`. Read large Base64 responses from the compatibility JSON. For `isError`, inspect `code` and distinguish the tool result from a JSON-RPC error. Representative codes include `ACCESS_DENIED`, `ARCHIVE_CHANGED`, `NOT_FOUND`, `INVALID_ARGUMENT`, `INVALID_UTF8`, `OUT_OF_RANGE`, `INDEX_NOT_AVAILABLE`, `LIMIT_EXCEEDED`, `CANCELLED`, `IO_ERROR` and `CORRUPT_ARCHIVE`. An index mismatch at startup is a startup error. Clients can skip unknown additional output fields. [Result schemas](ai-access.schema.json) · [MCP Tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

`locator.start` and `locator.end` are zero-based byte offsets into the original UTF-8 or binary file. The end is exclusive. Line numbers and model token positions use different units. `source_digest` is the BLAKE3 of the original file. `is_derived` identifies derived records. Partial reads verify the intersecting chunks and set `integrity.file_verified=false`. `truncated` and `next_offset` describe the displayed range and where to continue.

## Deterministic search and indexing

`auto` selects an available index or metadata. Scanning originals in Basic requires `mode=literal`, `allow_scan=true` and a prefix or extension filter. The scanner searches case-sensitive UTF-8 substrings in 64 KiB windows and returns exact original byte positions. Indexed literal matching is also available with a stored index. `fulltext` uses FTS5 unicode61/trigram and the existing short-Japanese-query route. `semantic` and `hybrid` use the existing supported models and vectors. `mode_requested`, `mode_used`, `route` and `missing` describe how the query ran. `coverage` describes the whole index. `scope_coverage` reports counts after the current filters, failures, unsupported and unindexed items, limits and completeness. `estimated_tokens` is the existing byte-length estimate. [Search engine (Japanese)](../docs/phase3-search.md)

A `.iaidx` file is an optional local cache. Its first 8 bytes are `IADAIDX1`, followed by the 32-byte Directory digest, the 32-byte BLAKE3 digest of the SQLite body and the SQLite database in the existing format. The reader also checks the METADATA digest, source digests and extractor/tokenizer generations. It rebuilds search tables in memory from validated text without executing arbitrary SQL against the stored FTS tables. Loading and searching the index require no original DATA. Regenerate the index if the schema, source or generation changes. Index creation retains the existing limits of 256 KiB per file, 4 MiB of text in total, 8,192 files and 8,192 segments. Publish to a new path to preserve existing data.

## Budgets and cancellation

- MCP allows 1–4 archives, two simultaneous operations in total and one per archive. The tool deadline is 3 seconds. OS and SQLite work stops cooperatively. An occupied worker counts against concurrency until it finishes.
- MCP allows up to 256 KiB per original range, 64 KiB of text, 256 B per query and 50 results. Each input frame is limited to 16 KiB and each response to 512 KiB. Per archive, metadata is limited to 4 MiB, the Reader's metadata workspace to 32 MiB and the verified chunk cache to 2 MiB. The index image has a separate 64 MiB limit.
- A regular call can perform up to 256 physical reads totaling 8 MiB and decode up to 8 MiB of original data. A literal search can scan 32 MiB across 200 files and decode up to 64 MiB. Partial results due to time, count or scope limits appear in `scope_coverage`. Work already performed counts even when the operation is subsequently refused.
- Server-wide budgets are 256 MiB each for physical reads, decoded originals and logical scanning, and 16 MiB for all stdout. Lower these at startup with `AIARC_MCP_SESSION_IO_BYTES`, `AIARC_MCP_SESSION_DECODE_BYTES`, `AIARC_MCP_SESSION_SCAN_BYTES` and `AIARC_MCP_SESSION_OUTPUT_BYTES`. Tool arguments cannot increase them.
- `opening_io` and `request_io` are counters at the application's `ReadAt` boundary. They distinguish `original_data_bytes`, `sidecar_index_bytes`, `raw_decoded_bytes`, `cache_hits` and `logical_scan_bytes`. They do not measure physical reads by the OS or tokens billed by an LLM.

Rust shares `ArchiveReader::{inspect,list,stat,read_range}`, `aiarc_intelligence::access::{bootstrap,resolve,metadata,read_text}` and `direct_search::{search,build_sidecar,load_sidecar,ScanBudget}`. [Evidence and verification](../docs/ai-direct-access.en.md) · [Security](../docs/security.en.md)
