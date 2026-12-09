# Intelligent Archive Basic 0.1

This is the byte-level specification of the experimental format. Its provisional extension is `.aiarc`. The Phase 0 SQLite prototype uses a different format. Integers in fixed-size structures are unsigned little-endian. Offsets are absolute from the beginning of the archive, lengths are in bytes and intervals are half-open. CBOR integers use RFC 8949 encoding. All reserved bytes must be zero. Hashes are 32-byte BLAKE3 outputs used to detect accidental corruption.

## Header and Footer

| Offset in Header | Length | Value |
|---:|---:|---|
| 0 | 8 | `41 49 41 52 43 0d 0a 1a` |
| 8, 10 | 2 each | major=0, minor=1 |
| 12 | 4 | 64 |
| 16 | 8 | Required flags. Zero for traditional Basic. Bit 0 enables Zstandard dictionary compression, described below. |
| 24 | 8 | Optional flags. The Writer emits zero. |
| 32 | 32 | Reserved |

The Reader rejects unknown required flags and versions other than 0.1. It preserves optional flags and can skip unknown optional sections under the conditions below.

History with multiple generations uses the separate [Snapshot 0.2 format (Japanese)](format-0.2.md). Exporting a selected generation produces a standalone Basic 0.1 archive in the format defined here.

Encrypted files wrap a complete 0.1 archive in a [0.3 envelope (Japanese)](format-0.3.md). A detached signature binds the entire file without changing its wire format.

| Offset within the final 96 bytes | Length | Value |
|---:|---:|---|
| 0 | 8 | ASCII `AIARCFTR` |
| 8, 10 | 2 each | major=0, minor=1 |
| 12 | 4 | 96 |
| 16 | 8 | Directory offset |
| 24 | 8 | Directory length |
| 32 | 8 | Actual file length |
| 40 | 8 | generation=1 |
| 48 | 32 | Hash of the stored Directory |
| 80 | 16 | Reserved |

The Reader checks the Header and final Footer, rules out addition overflow and verifies that the Directory ends exactly where the Footer begins. It does not search backwards for earlier Footers.

## Section Directory

The Directory begins with a u32 count followed by a zero u32. Each record is 64 bytes with the following layout. The Directory length is exactly `8 + 64 × count` and the count is 2–1,024. Verify the hash before using the contents.

| Offset | Type | Field |
|---:|---|---|
| 0, 4 | u32 each | type_id, flags |
| 8, 16 | u64 each | offset, length |
| 24 | 32 bytes | stored_digest |
| 56 | 8 bytes | Reserved |

- The first section starts at offset 64. Each section starts at the preceding end. The last ends at the Directory. Records are in physical order and each type_id is unique.
- DATA has type=1, flags=3 and a zero stored_digest. It may be empty. METADATA has type=2, flags=1 and a stored_digest equal to the hash of the stored CBOR. Exactly one of each is required.
- ZSTD_DICTIONARY has type=0x400, flags=1 and a stored_digest equal to the dictionary hash. It must occur together with Header required bit 0. Older Readers allowed type=0x400 with flags=0 as an unknown optional section. That combination retains its previous meaning.
- Other types may be skipped only if flags=0 and length>0. Full verification checks their stored hashes. Bit 0 is REQUIRED and bit 1 is CHUNK_VERIFIED. Undefined flags are rejected.
- The Writer emits DATA, METADATA and, if needed, ZSTD_DICTIONARY in that order. The Reader resolves each section's location through the Directory.

## METADATA

METADATA is a definite-length CBOR array in the order below. Integers and lengths of strings, byte strings and arrays must use their shortest encodings. Allowed primitives are integers of the appropriate sign and range, UTF-8 text, byte strings and null. Tags, maps, floating point, indefinite lengths and trailing bytes are rejected.

```text
[1, [file_record, ...], [chunk_record, ...]]
file_record  = [id, path, kind, size, mode, mtime_sec, mtime_nsec, content_digest, chunk_ids]
chunk_record = [id, digest, raw_len, stored_offset, stored_len, codec_id]
```

- IDs are consecutive u64 values starting at 1 in each table. File records are in lexicographic order of path UTF-8 bytes. Paths are relative to the root. Every non-root parent is an explicit directory. The root itself has no record.
- A regular file (kind=0) has a u64 size, a 32-byte source hash and an ordered array of reference IDs whose raw lengths sum to size. An empty file has no references and uses BLAKE3(empty). A directory (kind=1) has size=0, content_digest=null and no references.
- Mode is null or 0–0777. The two mtime fields are either both null or a signed i64 Unix second and nanoseconds in 0–999999999. Mode and mtime are the two supported additional attributes. Extraction applies host-supported values and safe permissions.
- A chunk digest is the 32-byte hash of the original chunk. Its u32 raw_len is 1–1048576. The stored_offset is absolute from the start of the archive. Its u32 stored_len is 1–raw_len. Raw (codec_id=0) requires equal stored and original lengths. Codec_id=1 is a single dictionary-free Zstandard frame shorter than the original. Check complete consumption of the standard frame, output length, window limit and original hash.
- Chunks are in physical order and cover DATA without gaps. Every chunk must be referenced. Repeated references to the same ID reuse identical source data. The Writer compares original bytes of candidates with matching digest and raw_len before sharing them.
- Listing requires no access to original data. A partial read validates the original hash of each relevant chunk. Full verification additionally checks the ordered original-byte hash of every regular file.

## Zstandard dictionary compression

Header required bit 0, a required ZSTD_DICTIONARY section and at least one codec_id=2 chunk must occur together. Raw and ordinary Zstandard chunks may coexist. Older Readers reject the unknown required flag. For import into Snapshot 0.2, create the source Basic 0.1 archive without dictionary compression.

The dictionary section stores one Zstandard dictionary of 8–4,096 bytes conforming to RFC 8878 §5. Valid dictionary tables and a nonzero dictionary ID are required. Codec_id=2 stores a single Zstandard frame with the dictionary ID explicitly present. The original length is 1–4,096 bytes and the stored length must be smaller. Apply the same frame-consumption, output-length, window and chunk-hash checks as for codec_id=1. A codec_id=1 frame must not require a dictionary. [RFC 8878 §5](https://www.rfc-editor.org/rfc/rfc8878.html#section-5)

Structural verification checks the presence, position and declared size of the dictionary and its chunk references. The Reader does not read the dictionary body to list files or verify structure. It checks the dictionary hash and format on the first codec_id=2 decode. Full verification reconstructs and checks every dictionary-dependent chunk.

## Portable paths and policy

Paths are relative UTF-8 strings with `/` separators. Reject empty components, standalone dots and dot-dots, control characters, backslashes, the Windows-forbidden characters `:<>"|?*` (colon, angle brackets, double quote, vertical bar, question mark and asterisk), trailing dots or ASCII spaces, and device names. Device-name checks cover extensions, different letter cases and the superscript digits ¹²³ for COM and LPT. Preserve the original spelling. Names that match under canonical equivalence and full Unicode case folding collide. Extraction must also create destinations exclusively.

Initial application limits are 1 TiB each for archive size, total logical size and extracted bytes, 4,096 bytes per path, 255 bytes per component, 128 levels, a combined 1 million files and directories, 2 million chunks, 4 million references, 256 MiB of stored CBOR and a 512 MiB metadata working-memory budget. Clamp counts to the remaining input length to avoid large allocations based only on declared sizes. The 1 MiB raw chunk limit is part of the wire format. The 8 MiB Zstd window, 16 MiB single-range limit and 64 MiB chunk cache are runtime policy.

## Errors

Exit code 3 indicates malformed data, 4 an unsupported specification or required feature, 5 OS I/O, 6 a resource limit and 7 an unsafe path or collision. An archive that fails verification must not be published as valid. [RFC 8949](https://www.rfc-editor.org/rfc/rfc8949.html) · [Windows filename rules](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)

## Fixed vectors

The Basic vector is 417 bytes. Its SHA-256 is `1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf`. DATA is 64..70, METADATA 70..185, Directory 185..321 and Footer 321..417. It contains `docs` and `docs/a.txt`. The latter contains `68 65 6c 6c 6f 0a` with BLAKE3 `8e4c7c1b99dbfd50e7a95185fead5ee1448fa904a2fdd778eaf5f2dbfd629a99`, mode 0644 and mtime −1 seconds plus 1 nanosecond. The Python inspection tool provides the annotated metadata bytes. [Basic vector](../fixtures/basic-0.1.aiarc) · [Python inspector](../tools/inspect_fixture.py)

In the Phase 0 Python environment, run `python tools/inspect_fixture.py fixtures/basic-0.1.aiarc`. Use `--create <nonexistent-path>` to generate the same bytes independently. The Rust check is `cargo test --locked -p aiarc-format t14`.

The dictionary vector is 4,962 bytes with SHA-256 `4d92a5cbb68d99a853617655f5345a8d622d32f49eb5465b9591989776058edc`. It has two files using codec_id=2 and one each using codec_id=0 and 1. [Dictionary vector](../fixtures/dictionary-0.1.aiarc) · [Independent generator and verifier](../tests/phase5/dictionary_vector.py)

## Universal Preview Protocol 1

The Preview profile uses the 0.1 Header, Footer and required sections, plus optional sections. The Basic Writer still emits the original two sections. The Preview Writer orders DATA, METADATA, PREVIEW_INDEX and, when needed, PREVIEW_PAYLOAD. The Reader resolves their positions through the Directory.

| type_id | flags | Contents | Maximum stored size |
|---:|---:|---|---:|
| 256 | 0 | PREVIEW_INDEX. Its presence identifies the Preview profile. | 14,352 B |
| 257 | 0 | PREVIEW_PAYLOAD. Display bytes concatenated in index order. | 4 MiB |

Each stored_digest is the BLAKE3 of all bytes stored in that section. Verify the index's stored_digest when reading it. Omit section 257 if total payload length is zero. Reject archives with 257 alone. Normal display checks the selected record's payload_digest. Full verification validates the media in every ready record and the stored_digest of both sections when present.

The index starts with the 8 ASCII bytes `IAPR0001`, followed by u32 count and u32 record length (112). All integers are little-endian. Its length is exactly `16 + 112 × count`, with count 0–128. Records are in ascending regular-file ID order, at most one per file. Obtain the original BLAKE3 for that ID from METADATA. If source_digest differs, treat the record as stale and withhold its display payload.

| Offset in record | Length | Value |
|---:|---:|---|
| 0 | 8 | file_id, u64 |
| 8 | 32 | source_digest, original BLAKE3 |
| 40 | 1 | status. 0 ready, 1 unsupported, 2 error, 3 stale |
| 41 | 1 | preview_kind. 0 attributes, 1 text_excerpt, 2 thumbnail |
| 42 | 1 | mime_type. 0 application/octet-stream, 1 text/plain (UTF-8), 2 image/png. Use the value corresponding to the kind. |
| 43 | 1 | generator_id. 1 identifies `aiarc-core`. |
| 44 | 2 | generator_version. 1 |
| 46 | 2 | Reserved, zero |
| 48, 52 | 4 each | width, height. Each is 1–128 for an image, zero otherwise. |
| 56 | 4 | locator. Byte count from the start of the original for text, zero otherwise. |
| 60, 64 | 4 each | payload_ref. Offset relative to the start of section 257, followed by length. |
| 68 | 32 | payload_digest, BLAKE3 of display bytes |
| 100 | 12 | Reserved, zero |

Each offset is the sum of the preceding lengths. All lengths sum to the length of section 257. Each length is at most 128 KiB. Ready text is at most 4,096 bytes and its locator equals its length. Empty UTF-8 text can have length zero and BLAKE3(empty). A ready image is a static, non-interlaced RGBA8 PNG containing only IHDR, one or more IDAT chunks and IEND. Compare indexed dimensions with IHDR, enforce size bounds and decode the image before passing it to the application. Treat text as plain text. Reject bidirectional controls and control characters other than LF, CR and tab. An attributes record must have status unsupported, error or stale and zero dimensions, locator, length and digest. The regular FileRecord is authoritative for name, size, mode and modification time.

Generation considers the first 128 regular files. Cut eligible text at a UTF-8 character boundary. For PNG/JPEG, accept at most 4 MiB of input and 2,048 px per dimension. Generate a PNG with the same aspect ratio and a longest side of at most 128 px. Unsupported formats and budget overruns fall back to attributes. A corrupt supported input has status error. Quick Look prefers a ready image whose source_digest matches. If none is available it chooses ready text.

The independently generated Preview vector is 679 bytes with SHA-256 `c52ff54ffb434a4bca35ad12e2ae08195c7045a2b81dbae10a17057e1437540a`. DATA is 64..70, METADATA 70..185, INDEX 185..313, PAYLOAD 313..319, Directory 319..583 and Footer 583..679. The excerpt for file_id 2 is the six bytes `hello\n`. [Preview vector](../fixtures/preview-1.aiarc) · [Python reference generator](../tools/preview_fixture.py) · [Reader and Writer tests](../crates/aiarc-core/tests/preview.rs)

## Intelligence 1

Optional section `0x0300` holds a closed SQLite index. Basic and Preview use the same required structure. An existing 0.1 Reader can skip this section and restore the originals. See the Context protocol for wire limits, update order, generation and source matching. [AI Context Protocol 1 (Japanese)](ai-context.md)
