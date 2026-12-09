# Basic 0.1 architecture

Basic stores originals losslessly in a single file so people and programs can list its contents and read just the ranges they need. This document describes the local development version that preceded the formal public specification.

Basic depends on `aiarc-cli → aiarc-core → aiarc-format`. The CLI defines arguments and output. Core reads, verifies, creates and extracts archives. Format defines the wire representation and validates references.

The Writer splits each file with FastCDC. When BLAKE3 and length match, it reconstructs the candidate and compares bytes before sharing a reference to the identical original chunk. A chunk is stored as a single Zstandard frame or Raw. Chunking parameters are the Writer's choice. The Reader uses the recorded chunk table.

The Reader reads the Header, Footer, Directory and METADATA through a file-handle-bound ReadAt. It indexes cumulative chunk ends within each source file and uses binary search for both ends of a requested range. It fetches and verifies DATA on demand and caches results per archive. All metadata is materialized in memory. Paged metadata for very large archives is a possible future specification change.

Preview 1 adds optional index and display-data sections. The 0.1 Reader checks the physical ranges of unknown optional sections and verifies their stored hashes in full verification. The macOS app, Quick Look Preview and Thumbnail targets share `aiarc-ffi → aiarc-core → aiarc-format`. Quick Look obtains an overview, the first 48 entries and at most one verified display payload. [Preview protocol](adr/README.en.md#0007) · [macOS integration](adr/README.en.md#0008)

The ReadAt decision records the index's memory cost, cache locking and the reasons for these choices. [ReadAt decision](adr/README.en.md#0004)

In the Intelligence configuration, the CLI and MCP share `aiarc-intelligence → aiarc-core`. METADATA and DATA remain authoritative. SQLite FTS5, extractive summaries and embeddings can be regenerated from selected originals. The MCP server retains authorized Readers and loads the text index on the first operation that needs it. Attribute queries and original-range queries use the existing Core API. [Optional section](adr/README.en.md#0009) · [Models and search routes](adr/README.en.md#0010) · [MCP budgets and measurements (Japanese)](phase3-mcp.md)

The HTTP-enabled CLI supplies `aiarc-http::HttpSource` to the same Reader. The HTTP crate retrieves stored bytes and checks the destination and version. Core validates metadata and chunks. Intelligence interprets the same SQLite index regardless of transport. [HTTP Range decision](adr/README.en.md#0011)
