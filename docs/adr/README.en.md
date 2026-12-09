# Architecture decision records

These decisions document the design at the time of adoption. Later records describe changes in scope, including the public macOS identifiers, direct access and distribution. Each entry links to its original Japanese record with references and verification details.

## Basic archive and filesystem

<a id="0001"></a>
### 0001. Chunk references, compression and verification

Phase 0 compared whole-file records, fixed 64 KiB chunks and three FastCDC layouts. Whole files needed 2 MiB of decoding for a 4 KiB request in the test. Fixed boundaries lost reuse when input shifted. The SQLite PoC measured real VFS reads and chunk sharing. Basic ships a standalone Reader. The Writer uses per-file FastCDC (16/64/256 KiB minimum/average/maximum) and the Reader accepts recorded chunks up to 1 MiB. The Cython and Rust chunkers need not produce identical boundaries. At Zstd level 3 the 13,633,010-byte corpus occupied 6,660,096 B with whole files, 6,701,056 B with fixed chunks and 4,313,088 B with average 64 KiB FastCDC. Deduplicate only after digest, length and byte comparison. Keep a Zstd frame only when shorter than Raw, irrespective of extension. Profiles use levels 1/3/15. Level 3 preserves the tar.zst baseline. Level 15 costs more CPU. Phase 1 starts with one worker since more workers slowed the PoC. Tests covered 270 files across 40 configurations, empty entries, damaged data, invalid ranges, links and extra frames. The SQLite experiment handled trusted temporary fixtures only. [Original (Japanese)](0001-chunking.md)

<a id="0002"></a>
### 0002. Metadata and Reader boundaries in Basic 0.1

Record typed section locations, independent chunks and CBOR metadata so the Reader can list and seek without scanning DATA. Check unknown optional sections' bounds and verify their stored hashes during full verification. Use typed minicbor reads with definite lengths, minimal encodings, remaining-input limits, count budgets and schema checks before allocation. Re-encode incrementally against the original bytes to verify canonical encoding without a second metadata buffer. Unicode normalization and locale-independent full case folding detect collisions, supplemented by exclusive output creation on the host. Metadata is fully loaded in 0.1. Paging would require another format specification. An independently generated 417-byte vector tests the fields and hashes in Python and Rust. [Original (Japanese)](0002-format.md)

<a id="0003"></a>
### 0003. Publishing archives and extracted trees

Use an existing physical parent directory controlled by the user. Open individual components relative to directory handles and reject links, Windows reparse points and special files. Stage archives and trees alongside their destinations. Sync and re-open an archive for structural checks, or verify every extracted original digest, before exclusive publication. Directory moves use NOREPLACE on macOS/Linux or a same-volume no-replace move on Windows. Fail on unsupported filesystems. Check open input identity and bytes read, and use quiescent input or an external snapshot when a point-in-time view is needed. Preserve owner access, remove group/other writes and report adjusted attributes. Unix syncs the parent after publication and reports separately if only this final sync fails. Extraction has a 24-hour default deadline, cooperative system-call boundaries and at most four concurrent operations per process. Same-user interference, inherited ACLs, abandoned staging and power-loss persistence have separate limits. Later local APFS changes are in 0005–0006. [Original (Japanese)](0003-filesystem.md)

<a id="0004"></a>
### 0004. Synchronous ReadAt and range lookup

Keep one open local file, using positional Unix I/O or a locked cursor, with identity rechecks and no async runtime dependency. Build a table of cumulative original chunk ends while validating metadata. Binary searches locate both ends at a cost of 8 bytes per reference plus each file's starting position. The per-Reader decoded cache is bounded by bytes and entries. Reading, decoding and verifying a miss under the same lock simplifies memory accounting for a sequential CLI, at the cost of contention for parallel reads. Open/list touch only structural data. Partial reads verify intersecting chunks. Full verification checks ordered original digests and stored unknown sections. Instrumented reads confirmed zero DATA for listing and warm repeated reads. [Original (Japanese)](0004-read-at.md)

<a id="0005"></a>
### 0005. Synchronizing extraction on local APFS

Identify local APFS and its device through the staged directory handle. After digest and attribute checks, fsync each file and each child directory in depth order. Wait for F_FULLFSYNC on the staging root to flush earlier synced writes on that device. Use individual full sync on other devices or if detection fails. Recheck identity and deadline, rename exclusively and sync the destination parent. Retry EINTR and surface other failures, reporting if the completed output already exists. This removes a device-cache flush per small file without holding all handles open or adding worker queues. Power interruption and external-drive behavior were not measured. Other filesystems retain the prior sync path. [Original (Japanese)](0005-apfs-extraction-sync.md)

<a id="0006"></a>
### 0006. Parallel extraction of small files sharing a parent on local APFS

Group consecutive regular files up to 1 MiB under one verified parent. Split groups of at least 32 across at most four workers, including the caller. The caller handles unassigned groups if thread creation fails. Keep directories, large files and other filesystems sequential. Each worker opens exclusively without following links and performs the same chunk, file, attribute and sync checks. Collect warnings per worker. Stop new work after an error and join all workers before returning or publishing. Shared parent handles plus parallelism cut aggregate time in the follow-up comparison from 50.43 to 46.95 ms and median CPU from 64.05 to 51.83 ms. [Original (Japanese)](0006-parallel-small-file-extraction.md)

## Previews, search and portable readers

<a id="0007"></a>
### 0007. Read one selected preview independently

Append a small index (at most 128 records, 14,352 B) and consecutive payloads to Basic. Match file ID and original BLAKE3 before using a record. Read only its bytes through ReadAt. This avoids duplicating metadata and preserves old Readers' ability to verify and extract originals. Take the preview from the same stream used for hashing. Generate at most 4,096 UTF-8 bytes or a static RGBA PNG up to 128 px. Limit time, input dimensions, bytes and decoder allocation (48 MiB best effort). Format or budget failures preserve originals. Basic CLI omits image generation, while bounded PNG validation remains available. An older Reader verified the independent fixture, and opening/listing/previewing read zero DATA. Assign a new optional type to incompatible future indices. [Original (Japanese)](0007-preview-protocol.md)

<a id="0008"></a>
### 0008. Share the Reader between Finder and the app

Phase 2 targeted Apple Silicon and macOS 14, tested on 26.6.2 with ad hoc signatures and development identifiers. Export one archive UTType for both Quick Look extensions. The SwiftUI app obtains sandbox access via AppKit panels. Selecting a parent places staging and exclusive output inside its grant. Reuse the open Reader for paging, search, preview and selective extraction. Quick Look uses an NSViewController for Space and QuickLookThumbnailing for icons. Both share the static library, request no network entitlement and bound read intervals, duration and count. Validate embedded digests, image type/frame count/dimensions, and render text as plain text. Production identifiers and signing came later. [Original (Japanese)](0008-macos-quicklook.md)

<a id="0009"></a>
### 0009. Store a regenerable search index in an optional section

Explicit indexing creates a new standalone archive from originals chosen by the user. SQLite and model code live outside Core. Core provides verified metadata identity, bounded optional reads and exclusive publication. Copy the original header, DATA, METADATA, previews and unknown sections at their existing absolute offsets. Append the new index and exclude a previous trailing index when rebuilding. Replacing a non-trailing index would require layout conversion rules. Reuse same-parent staging, sync and no-overwrite publication and fully verify the staged archive. Copy and full verification add cost, but a damaged index alone can be rebuilt from intact sources. [Original (Japanese)](0009-intelligence-section.md)

<a id="0010"></a>
### 0010. Local model selection and search routes

The creator selects inputs, summaries and embeddings. The operator selects allowed MCP archives and models. Validate SQLite DDL, types, sizes and source digests and rebuild FTS5 in memory. Use fixed parameterized SQL and withhold SQL/FTS operators from clients. Record installed Apple Natural Language model ID, revision, dimensions, license provenance and preprocessing. The English word model sums in-vocabulary vectors over at most 128 tokens and L2-normalizes. Optional sentence models depend on OS availability. No model download is required. Use exact Float32 cosine for semantic search, reciprocal rank fusion for hybrid and stable segment order for ties. At 384 vectors, approximate alternatives offered no advantage. A missing or mismatched model makes semantic search unavailable. Explicit fallback reports the route and omissions. Cite original byte offsets and hash. [Original (Japanese)](0010-local-search-and-models.md)

<a id="0011"></a>
### 0011. Pin HTTP Range reads with a strong ETag

Probe a static object with GET bytes=0-0. Demand a strong ETag, 206, exact length and range. Send If-Match and identity encoding on subsequent requests. Reject version changes, 200 and 412. Keep reqwest/rustls in optional remote support. Pin resolved addresses after checking all candidates, disable redirects and environment proxies, and redact signed URLs. One handle binds one HTTPS URL. Loopback literals require explicit test mode. Use a blocking worker from async applications. Coalesce only contiguous chunks actually needed (up to 16 hints and 1 MiB). Cache stored HTTP bytes separately from verified Core chunks. Clones share budgets of 512 requests, 64 MiB, 10 s per attempt, one transient retry, 2 MiB/128 cached entries. Revalidate on operation boundaries. Metadata and lazy text search share local verification. [Original (Japanese)](0011-http-range-reader.md)

<a id="0012"></a>
### 0012. Bind the local Reader to Python

PyO3 exposes ArchiveReader as Archive. A separate Cargo workspace and maturin produce source distributions and CPython 3.10+ abi3 wheels. The interpreter and development libraries stay outside ordinary builds. Use LLVM-MinGW and python3.dll for Windows x64, remap build paths and validate on native Windows. Open once, verify structure, recheck handle identity, search metadata directly and reuse lazily loaded FTS. The SDK maps shared Serde structures to Python dictionaries/lists. Release the GIL for I/O, search and full verification. A context manager or close releases resources and prevents new operations while existing references can finish. Whole reads verify file digests, ranges verify chunks. Each returns at most 16 MiB. [Original (Japanese)](0012-python-sdk.md)

<a id="0013"></a>
### 0013. A Windows viewer with in-app previews

Use Windows Forms and installed .NET Framework for native file selection, listing and drawing, sharing the macOS Rust C ABI for structure, identities and preview checks. The existing cross-compiler suffices without Tauri/WebView2 or a new C++ build toolchain. The prototype displays previews within the viewer. An Explorer handler would need separate registration, host-provided stream input, low-integrity operation and cancellation, corrupt-input and latency tests before choosing distribution identifiers. Native NTFS Core, search and Python checks preceded this decision. [Original (Japanese)](0013-windows-viewer.md)

<a id="0014"></a>
### 0014. A Wasm Reader for a local browser File

Share Rust format, decoding, hashes and listing schema. Keep filesystem-dependent native writing and extraction on Unix/Windows. A dedicated browser Worker supplies synchronous ReadAt via Blob.slice and FileReaderSync on an explicitly selected File. Check u64 offsets before crossing into JavaScript. Replacing the file or a 90 s timeout terminates the Worker. Link the existing Zstd C decoder with Wasm Clang/llvm-ar and an independent lockfile. Bound stored metadata to 8 MiB, parsing to 64 MiB, each read to 1 MiB, chunk cache to 8 MiB and linear memory to 256 MiB. Full verification accepts at most 64 MiB stored/256 MiB logical, while larger archives can still be listed within budget. Browser identity checks depend on File semantics. Render paths and text as strings. [Original (Japanese)](0014-browser-reader.md)

<a id="0015"></a>
### 0015. Carry source locators through Lance exchange

Keep Lance/Arrow in the Python experiment. Export complete image/text bytes, UTF-8 segments with extractor and half-open original offsets, and model-specific fixed-size float32 vectors keyed by segment ID. Input file IDs belong to the exporting archive. Import via a private temporary directory and existing Core Writer. Regenerate segments from the imported originals, compare path, hash, range, extractor and text, then attach stored vectors to the new segment identities and check dimensions and L2 normalization. Publish exclusively. Byte/vector equality establishes transfer fidelity. Authenticating which model produced a vector needs a trusted source or signature. [Original (Japanese)](0015-lance-exchange.md)

## History, protection and local media experiments

<a id="0016"></a>
### 0016. Append-only commits and export to Basic

Snapshot 0.2 commits link to the previous committed Footer and its BLAKE3. Append without rewriting headers or old generations. Export any generation as standalone Basic 0.1. Ingest a complete current Basic file set. Compare decoded bytes as well as digest and length for reuse from the immediately preceding generation. A per-generation map presents virtual Basic positions so the existing Reader lists, reads and extracts it. Under an exclusive handle lock verify the end, sync frame body and Directory, then append and sync the commit Footer. Recover only an incomplete tail reached by forward validation. A separate frame-length checksum prevents corrupt lengths from triggering truncation. Corrupt committed history requires backup. Omitting a file expresses logical deletion. Locks coordinate cooperating writers and process-kill tests do not establish power-failure durability. [Original (Japanese)](0016-snapshot-commits.md)

<a id="0017"></a>
### 0017. Encrypted envelopes and detached signatures

Envelope 0.3 wraps unchanged archive bytes in individually authenticated blocks behind ReadAt. Existing 0.1 and 0.2 readers operate on selected decrypted blocks. Encrypt updated history into a new envelope. RustCrypto XChaCha20-Poly1305 binds sequence and header through AAD. Fix Argon2id parameters, separate key purposes with BLAKE3 contexts and generate fresh salt/nonce prefixes on reencryption. Detached signatures bind all bytes, including ciphertext, without sharing the passphrase. Trust public keys separately, reject weak/noncanonical keys, and store secret seeds encrypted with a distinct envelope purpose. Use ed25519-dalek 3.0 and curve25519-dalek 5.1 or newer for the AVX-512 advisory. Publish verified outputs exclusively. Freshness, revocation and hiding archive length require mechanisms outside this format. [Original (Japanese)](0017-archive-protection.md)

<a id="0018"></a>
### 0018. Individual compression with a 4 KiB Zstandard dictionary

Optionally use a caller-provided dictionary when a frame for an original chunk of at most 4 KiB beats both Raw and ordinary Zstd. Reuse FastCDC, hashes and deduplication. If no chunk benefits, emit traditional Basic unchanged. Use a required flag, hashed dictionary section and dedicated codec, retaining the historical meaning of an optional section of the same type. Snapshot 0.2 ingestion still expects dictionary-free Basic. libzstd validates dictionary tables and ID, single frames, bounds, output and hashes. Lazily verify/cache the dictionary on first use. Training is separate and can use shareable data. Sparse workloads may lose space to the roughly 4 KiB overhead. Envelope encryption covers the dictionary too. [Original (Japanese)](0018-small-file-dictionary.md)

<a id="0019"></a>
### 0019. Local image similarity with Apple Vision

On macOS 14+, the optional probe ranks static PNG/JPEG with Vision FeaturePrint revision 2, using computeDistance on the same revision and file ID to break ties. No matching joint image/text model was found locally. Keep Vision observations in memory, separate from the Intelligence text-vector format. ImageIO checks actual type, frame count and dimensions and makes an oriented image up to 512 px from the source for ScaleFit. Limit a source to 4 MiB and 2,048 px per side, candidates to 128 and their total to 64 MiB. Return verified file identity, original hash and whole-file range after all queries and final source recheck. Missing Vision is unsupported. [Original (Japanese)](0019-local-image-similarity.md)

<a id="0020"></a>
### 0020. Text queries over local image classification labels

Vision classification revision 2 yields up to eight English labels per image, ordered by confidence. Reuse the bounded oriented-image preparation and verified locators. Lexical scoring weights the fraction of matched query terms by classification confidence. Hybrid combines 0.7 lexical and 0.3 cosine, then applies confidence, giving cosine no credit below 0.35. Use local apple-word-en and expose lexical fallback for out-of-vocabulary input. Missing model is an error for requested hybrid. Lexical mode does not open an embedding model. Keep labels/vectors in memory in the opt-in probe until retrieval quality across languages and image vocabulary is evaluated. [Original (Japanese)](0020-text-retrieval-over-image-labels.md)

<a id="0021"></a>
### 0021. Report actual video frame time

Sample video every second via AVFoundation and compare frames with a query image using Vision FeaturePrint revision 2. Return the requested and actual sample times and use the latter for interpretation. Identify the video by verified ID, path, hash and whole-file interval. Place only a verified original under an internally generated temporary filename. Deny external references, require self-contained tracks and H.264, and bound size, duration and frame count. Keep results transient. AVFoundation and Vision belong to the optional video probe. [Original (Japanese)](0021-video-frame-search.md)

<a id="0022"></a>
### 0022. Search transcripts against original audio times

Verify complete 16 kHz, 16-bit mono PCM WAV originals through the Python SDK and check their WAV structure. Return the Core locator and half-open millisecond intervals calculated from original sample positions. Use installed CTranslate2 Whisper tiny on CPU int8 with prechecked local model/tokenizer files. Silero detects speech regions. Transcribe regions separately and add start-sample offsets, recovering a later synthetic utterance missed by whole-file transcription. Index transcripts only in memory with FTS5 unicode61, bound quoted query terms, sort by BM25 then source order, and record input bounds and model/package versions. [Original (Japanese)](0022-local-speech-search.md)

<a id="0023"></a>
### 0023. Find similar OBJ meshes by surface shape

Use installed Blender OBJ import and bundled NumPy in an independent opt-in command. The Python SDK verifies source and file ID. Prevalidate finite vertices, triangle indices, bytes and counts, then regenerate only the allowed geometry into a private temporary directory under generated names. Run Blender with clean preferences, automatic execution disabled and a private profile. Sample 4,096 area-weighted points with a fixed seed, center and normalize by RMS radius. Compare 19 radial quantiles, 19 pair-distance quantiles and three covariance eigenvalue ratios by L2 distance, breaking ties by file ID. Return original locators. Mirroring, similar distributions, face order and retriangulation limit discrimination. [Original (Japanese)](0023-local-mesh-similarity.md)

<a id="0024"></a>
### 0024. Search visible PSD layers by name

Read complete verified originals with the Python SDK, accepting standard 8-bit RGB PSDs. Validate header and section limits before psd-tools, bounding bytes, objects and nesting. Name search does not decode pixels or open smart objects. Visibility comes from each layer and its ancestors. Search visible leaves, include groups in paths and assign zero-based depth-first layer numbers including hidden leaves. Use the whole-file range plus layer number for attribution. In-memory FTS5 uses NFKC/casefold and quoted phrases with word boundaries and Japanese characters. Return up to five results ordered by BM25, file ID and layer number. [Original (Japanese)](0024-local-psd-layer-search.md)

## Filesystem interoperability and synchronization

<a id="0025"></a>
### 0025. Read-only Basic mounts with Linux FUSE

The independent aiarc-mount experiment uses fuser 0.18.0 and the existing Core Reader. Root inode is 1, archive inodes are file ID + 1, listing resumes by entry number, and direct I/O sends bounded requests to Core. Check chunk hashes and open identity, returning EIO on failure. Use full verify for complete file digests. Mount owner-only with ro,nodev,nosuid,noexec,default_permissions, caller UID/GID, 0444/0555 and original mtime. Validate physical empty mount directory, ownership and ancestors. Require Linux 5.8+ statx mount-root information to prevent overlays. Test with isolated Linux containers, /dev/fuse and CAP_SYS_ADMIN on the mount side. Other OS mount stacks need separate evaluation. [Original (Japanese)](0025-linux-read-only-mount.md)

<a id="0026"></a>
### 0026. Use the upstream DwarFS Reader in a separate command

Use public DwarFS 0.15.10 filesystem_v2 in an independent C++23 build linking upstream MIT Reader/Common/Decompressor components. Use the separate mkdwarfs only to create test images. Open regular local files without following links, pass the descriptor to file_view with pread and compare size, mtime and ctime before/after. Resolve archive path components without following internal symlinks, report special leaves as unsupported and buffer complete requested output before writing stdout. Use upstream FULL verification plus independent dwarfsck and original SHA-256 checks. Keep normal Rust dependencies unchanged. [Original (Japanese)](0026-dwarfs-reader-api.md)

<a id="0027"></a>
### 0027. ZIP exchange using Python and the Core CLI

The independent script uses zipfile for listing/writing, zlib for Deflate and CRC, and Core for Basic creation, verification and extraction. Prevalidate ZIP32 end records and extents, compare central/local headers and descriptors, enforce stream end, output size and CRC. Reject unsafe paths, special files and normalization/case collisions including implicit parents. Unflagged names default to ASCII with explicit encoding for known producers. Pin source and destination parent descriptors, stage privately, compare the planned inventory with converted paths/sizes, sync and publish by exclusive hard link. These checks protect against concurrent output and parent replacement. [Original (Japanese)](0027-local-zip-exchange.md)

<a id="0028"></a>
### 0028. Compact the latest contiguous snapshot generations

Snapshot compact --keep-last N writes the latest N generations oldest first to a new Snapshot 0.2 numbered from 1, recording the old/new mapping. Copy stored chunks, materialize inherited references in the first retained generation, remap subsequent references and regenerate Footer chains, maps and checksums. Preserve paths, attributes, digests and codecs so each retained Basic export is byte-identical. Hold a shared input lock, fully verify all committed generations including discarded ones, require recovery of incomplete tails, fully verify the staged output and recheck input identity before exclusive publication. [Original (Japanese)](0028-snapshot-history-compaction.md)

<a id="0029"></a>
### 0029. Delta synchronization with immutable objects and conditional HEAD

Reuse verified Basic stored-chunk boundaries and snapshot generation projections. Store identical compressed chunks once even if they move. Store all remaining bytes as immutable objects so reconstruction yields a single compatibility file. Metadata or codec changes can require retransferring an entire fragment. Create local objects exclusively and compare HEAD under lock. Retry by reusing uploads and restore earlier committed manifests. Postpone in-place deletion while writers may still need unreferenced objects. BLAKE3 checks content. Authentication, encryption and rollback detection require separate controls. The S3/R2 design maps new objects and initial HEAD to If-None-Match: * and updates to If-Match with the observed ETag. Verify content with BLAKE3. [Original (Japanese)](0029-local-delta-sync.md)

<a id="0030"></a>
### 0030. Compact a sync store by copying committed history

Starting from the observed HEAD, copy all committed manifests and reachable objects into an independent new store, preserving bytes, revisions and HEAD. Objects are uploaded before writers lock HEAD, so deleting unreferenced objects in place could race with an active writer. A concurrent commit leaves the copy at its initial HEAD. Report excluded files observed during traversal. Hash-check independent copies, reconstruct every generation from the new store, verify archive hash and originals, and publish exclusively. Reject a destination inside the source by directory identity. Bound both individual revisions and cumulative sizes/reference counts. [Original (Japanese)](0030-sync-store-compaction.md)

<a id="0031"></a>
### 0031. Exercise conditional S3 writes on loopback

Use a loopback-only Python adapter, AWS SDK for signing/HTTP, store v1 and the Rust CLI for manifests, verification and exclusive publication. Create immutable objects and first HEAD with If-None-Match: *. Update an existing HEAD with If-Match on the observed ETag. Treat 409/412 as conflicts. Following a lost response, reread HEAD and confirm success only if it matches the intended manifest. Otherwise report unknown status and avoid unconditional write or automatic retry. Read existing objects back and compare bytes, accounting for verification reads separately. Restore only reachable manifests/objects with 1 MiB per object and 16 MiB of history. Provider-specific checksums, HTTPS, authorization, auditing and controls on object mutation require live verification. [Original (Japanese)](0031-loopback-s3-sync.md)

<a id="0032"></a>
### 0032. Verify synchronization in a dedicated private R2 bucket

Keep the S3 emulator loopback-only. A separate R2 adapter pins the account's canonical HTTPS endpoint and a dedicated test bucket. Use SDK signing/TLS and reject cross-origin redirects, other buckets, proxies and unintended retries. Use conditional PUT, signed SHA-256 payloads and Content-MD5. Use bounded actual data and BLAKE3 to check restoration and object reuse. Probe CRC64/NVME support separately. The test uses synthetic input, private storage and temporary bucket-scoped object credentials. Manage billing/administration separately, then remove objects, confirm bucket deletion and revoke the token. Omit credentials and the account ID from results. [Original (Japanese)](0032-private-r2-sync-validation.md)

<a id="0033"></a>
### 0033. Search encrypted indices through authenticated reads

With protection and intelligence enabled, protect search opens envelope 0.3 through the existing terminal/stdin authentication and passes authenticated ReadAt to ordinary search. Use the latest committed snapshot generation. Reuse selectors, response schema, source locators, in-memory SQLite and budgets. Decrypt only necessary blocks into memory, avoiding a temporary plaintext archive. CLI arguments, stdout, swap and the storage of results have their own exposure boundaries. Preserve typed AEAD failure and exit 3/Python exception across full-text, semantic and fallback routes. Authentication failure returns no results. Metadata-only search and ordinary missing-index/model behavior remain available. [Original (Japanese)](0033-protected-search.md)

<a id="0034"></a>
### 0034. Stabilize protected input and validate queries before unlocking

On Windows, open inputs for encryption, decryption, protected reading, signing and signature verification with read sharing only, plus size/mtime rechecks. A conflicting writer is an I/O error. Unix uses a held descriptor and size/mtime/ctime. The change leaves ordinary Basic handles and wire formats intact. Validate search query and filters before Argon2id or index loading. An AEAD failure never starts fallback. Between independent commands, keep the verified copy in a trusted directory since one command cannot retain another's handle. Document inherited ACLs, residual plaintext on abnormal termination and post-publication parent-sync failures. [Original (Japanese)](0034-release-security-input-boundaries.md)

<a id="0035"></a>
### 0035. Let the OS manage the lifetime of staged plaintext

Named temporary plaintext could survive a killed decrypt process on APFS, ext4 and fixed NTFS. Stage on the destination filesystem and publish only after complete verification and sync. On macOS confirm the temp file is unlinked before writing, then clone from its descriptor to the new name with fclonefileat. Linux uses O_TMPFILE, validates procfs descriptor identity and publishes with linkat. Windows requests FILE_FLAG_DELETE_ON_CLOSE before writing, checks the destination again after creating the empty stage to catch short-name aliases, and publishes a no-replace hard link using held handles. Closing removes the original temporary link. Require a restricted parent on Windows. Fail if the operation is unsupported. Never sweep other files or stream partial plaintext into the final name. A failed Unix parent sync after publication reports the existing output. This protects directory-visible residue after a process stop. Power loss, secure erasure, other copies, protect extract and protect read have distinct guarantees. [Original (Japanese)](0035-plaintext-staging-lifetime.md)

<a id="0036"></a>
### 0036. Remap paths in public release CLIs

Build the all-feature CLI offline from fixed sources and vendored Cargo packages. Debug stripping alone can leave paths in diagnostics. Map repository, dependencies, build output, toolchain, temp and SDK/compiler paths to virtual paths with Rust --remap-path-prefix and native -ffile-prefix-map, then strip debug information and symbols. Scan the actual executable as UTF-8 and UTF-16 in both endiannesses for explicit roots, home/temp patterns and Windows drive/UNC paths. Associate the scan and behavior tests with the executable SHA-256. Check new build roots explicitly. Distribute the CLI separately from machine-identifying evidence. [Original (Japanese)](0036-release-build-paths.md)

<a id="0037"></a>
### 0037. Public macOS distribution identifiers

Adopt the developer-selected app ID dev.domizo.intelligentarchive, child IDs .preview and .thumbnail, exported type .archive, CLI signing ID .cli and CLI DMG ID .cli.dmg. App documents and Quick Look declare the same type. Keep .aiarc and application/x-aiarc. On a Mac with older development registrations, check the actual resolved type and extension path. Use Developer ID Application with a secure timestamp, sign extensions before their containing app, enable Hardened Runtime and use the defined sandbox entitlements. The distribution design uses signed, notarized DMGs for the app and CLI. [Original (Japanese)](0037-macos-distribution-identifiers.md)

<a id="0038"></a>
### 0038. Create archives from a Finder service

The app provides a Finder-only macOS Service accepting file URLs via NSSendFileTypes and NSRequiredContext. Set the English default menu title and localize Japanese in ServicesMenu.strings. Default the destination to the common parent and obtain writing access with the system panel. The C ABI ia_pack_selection passes selections straight to the existing Writer. Multiple roots retain their names at the top level. Single selection keeps prior layout. Reuse name checks, change detection and exclusive output. O_NOFOLLOW_ANY and O_SEARCH allow safe traversal without requiring read access to all ancestors. Use device/inode for containment and retain existing user-selected read/write sandbox rights. [Original (Japanese)](0038-finder-compression-service.md)

## Direct AI access and local inference

<a id="0039"></a>
### 0039. AI direct access to existing Basic archives

Build Bootstrap dynamically from verified Basic 0.1 metadata, retaining Header, Footer, Directory, METADATA and existing Readers/Writers. Encrypted input uses explicit unlock. Reuse optional FTS5, source validation and rmcp startup authorization. An optional external index holds searchable plaintext. Bind it at startup and keep source path/digest authoritative. Auto search avoids scanning Basic originals. Literal scans require permission and scope. Measure cache, verified chunks, text and wire bytes separately. Keep compatibility JSON in content[0].text, transmitting Base64 over 16 KiB once (about 89 KB versus 177 KB for a 64 KiB range). Preserve limits of four archives, 256 B queries and three-second deadlines with independent cumulative budgets. Use protected plaintext staging for .iaidx. Refuse inherited macOS ACLs or Windows DACL grants beyond the current user, SYSTEM and administrators. Fail closed if effective privacy cannot be established. Existing indexed/segment calls and Finder compatibility remain. [Direct-access contract](../../spec/ai-access.en.md) · [Original (Japanese)](0039-ai-direct-access.md)

<a id="0040"></a>
### 0040. Bridge Codex Responses API namespaces for local inference

The tested llama.cpp version could not consume the namespaced MCP tools sent by Codex. A diagnostic relay maps four allowed Basic tools, translating names and history in both directions and removing null variants from the model-facing schema. Codex executes calls. The actual MCP server validates original selectors and permissions. Keep test integration separate from normal startup. The later daily-use launcher shares the conversion, binds a relay to loopback with a per-run key, allows one archive and scopes child processes to one question. Its model schema exposes metadata and explicit literal search. Scope and scan permission still come from the actual model arguments. Unapproved calls are refused. The ordinary project build does not start this launcher. [Original (Japanese)](0040-codex-local-responses.md)

<a id="0041"></a>
### 0041. Ask a local AI about a Basic archive in the macOS app

Add a toolbar question sheet to the sandboxed app. A bundled XPC service starts the local inference runner, verifies the containing app's code hash and allows one execution at a time. Reuse the Python runner, send the question via stdin and return one JSON document with answer and citations taken from successful original reads. Never infer provenance from model prose or extract originals to disk. Initially include the XPC service/MCP CLI only in a local variant with its own app identifier. The later distribution design must verify runtime delivery, signing and notarization. [Original (Japanese)](0041-macos-local-ai.md)

<a id="0042"></a>
### 0042. Bundle optional local AI support in the macOS DMG candidate

Add XPC, an MCP-enabled CLI and Python relay to the existing dev.domizo.intelligentarchive app alongside Finder/Quick Look. Give the GUI no additional network entitlement, authenticate the app/XPC connection and confine Codex/inference communication to loopback. Users supply Python, Codex, llama.cpp and a local model. Discover models in LM Studio's default location or let the user choose a GGUF. Setup checks do not load models or run inference. Include setup instructions in the DMG. The historical local candidate used inside-out Developer ID signing without timestamps and a read-only DMG. Public release requires secure timestamps, notarization and a normal Gatekeeper installation check. [Original (Japanese)](0042-distribution-local-ai.md)

## macOS previews and desktop integrations

<a id="0043"></a>
### 0043. Preview selected original images and videos in Quick Look

Load the overview, 48 entries and embedded preview first. Read original DATA only on selection, rechecking the original Directory digest and item ID. Cancel on selection change or close. JPEG, PNG, HEIC and HEIF have a 32 MiB in-memory limit. Validate actual type, dimensions and pixels before displaying at up to 2,048 px. For self-contained MP4/MOV, reject protected media and external track references and check track count/dimensions. Use AVPlayerView and an in-process URL serving at most 256 KiB per request. Bound preflight metadata to 8 s/16 MiB, disable external playback, retain sandboxing and avoid whole-video staging. Codec support depends on system AVFoundation. A failed preview leaves the listing usable. [Original (Japanese)](0043-quick-look-original-media.md)

<a id="0044"></a>
### 0044. Page the Quick Look list in groups of 48

On “Show more,” request up to 48 records after the last ID through a dedicated C ABI. Switch to lazy row rendering after appending, then scroll to the first new row. Retain loaded items and selection across failures and retry from the same place. Reopen metadata read-only and compare the initial Directory digest. Each page reuses 1 MiB metadata, 4 MiB/64 I/Os, 750 ms and 16 MiB of Reader memory. Paging reads no original DATA or further preview payloads. Cancel on close or archive change. These pages are a Finder interaction independent of the on-disk format. [Original (Japanese)](0044-quick-look-list-pagination.md)

<a id="0045"></a>
### 0045. Search filenames in Quick Look (superseded)

[Decision 0046](#0046) removed this feature from Quick Look. The historical design opened a filename search after loading the first 48 entries and read the clipboard only after the user clicked Paste. A dedicated C ABI matched the last path component using normalized case and Unicode forms. Results followed archive order in pages of 48, with a 512-byte UTF-8 query limit. It shared the page budgets, source identity, cancellation and existing selected-media Reader. Queries stayed out of logs/history. SwiftUI retained its root view. Direct keyboard entry failed on the test Mac even in a focus-requesting diagnostic build, motivating the tested paste-only design. [Original (Japanese)](0045-quick-look-filename-search.md)

<a id="0046"></a>
### 0046. Put path search and original previews in the macOS app

At the user's request remove all filename search, including paste, from Quick Look after direct keyboard entry proved unreliable. The app searches relative paths including folders with existing Reader pages, opens original previews by item ID and offers stored previews in details. The app and extension share image validation and AVFoundation range reads. Each controls its own selection and state. Match Directory digest and item ID, apply 0043 media limits, disallow external playback/references and cancel obsolete requests without temp files. Quick Look keeps the overview, first 48 items, additional pages and original previews. Preserve the old search symbol in the static C ABI v1 library without linking it into Quick Look. Original text followed in 0047. [Original (Japanese)](0046-macos-search-and-media.md)

<a id="0047"></a>
### 0047. Preview original text in the app and Quick Look

On explicit selection, verify Directory digest, ID and source size, then read and verify up to the first 64 KiB. Listing remains metadata-only. Identify candidates by filename, accept UTF-8 with or without BOM and BOM-marked UTF-16LE/BE, and render validated text as plain text, including HTML, Markdown and code. Drop only the incomplete final code unit/sequence caused by the byte limit and mark the excerpt. Show empty input explicitly. Reject invalid encoding and binary controls other than tabs and line breaks. The same selection path and existing C ABI support Basic and Preview. Embedded excerpts retain their own format rules. [Original (Japanese)](0047-macos-original-text-preview.md)

<a id="0048"></a>
### 0048. Window-sized previews, keyboard navigation and selective extraction

Scale images proportionally within the detail pane/window. Preview Only collapses the list, overview and details while retaining the same HSplitView detail, selection and video player. Back to List or Escape restores them. The selected item action reuses the save dialog and exclusive extraction path. Build 17 placed Preview Only next to the filename and navigated between images/videos across pages with left/right keys. An app-local event monitor handles unmodified arrows before AVPlayerView only in the active preview window, passes events through for sheets/modals, and unregisters/cancels pending paging on exit. Later extend navigation to all files, displaying metadata for unsupported types. Left/right move one file, up/down jump to first/last, skip folders, preserve current item at boundaries and use active filters and metadata pages. Load only the eventual selection and keep it selected when returning. [Original (Japanese)](0048-macos-window-preview.md)

<a id="0049"></a>
### 0049. Render PDF pages in the macOS app

Show a selected PDF in details or Preview Only. Dedicated page buttons show current/total pages, leaving arrow keys for files. Read a verified original into memory with a 32 MiB cap. Use Core Graphics on documents with 1–5,000 pages, honor crop and rotation, and draw a static page on white up to 2,048 pixels on its long edge. Do not write source/rendering to disk or activate links, forms, attachments, actions or the network. Locked, unreadable or over-limit documents fall back to file info. A page-render error preserves navigation to other pages. [Original (Japanese)](0049-macos-pdf-preview.md)

<a id="0050"></a>
### 0050. Copy an archive-specific Codex Desktop setup prompt

The toolbar shows the current compatible 0.1 archive and copies setup instructions only on request. Project configuration and chat paste happen outside the app. Use existing stdio MCP with a JSON argument array, passing --allow-archive and exactly one resolved absolute path as separate arguments. Reject controls/newlines/bidirectional controls. Use the bundled MCP CLI when present or a trusted compatible CLI. Request registration in a trusted local project and confirmation before changing a registration pointing elsewhere. The prompt contains a local path. A cloud model may receive it and retrieved contents. Use local AI for Mac-only questions. [Original (Japanese)](0050-macos-codex-setup-prompt.md)

<a id="0051"></a>
### 0051. Provide a Claude Desktop extension from the app

Bundle a .mcpb containing its manifest and signed Apple Silicon MCP CLI. The Claude Desktop tab lets users open it directly or save it for selection in Claude Desktop. Claude handles installation consent and the required single file picker. Pass its path as a distinct --allow-archive argument and use the existing read-only Reader for search and original-range checks. Claude manages the installed extension and selected file. Retrieved results may reach its cloud model. Local AI remains the option for keeping both question and content on the Mac. [Original (Japanese)](0051-macos-claude-desktop-extension.md)

<a id="0052"></a>
### 0052. Read local archive attachments from a Codex chat

A local Codex Desktop chat can select an .aiarc. The installed skill passes only the path supplied by that chat to the existing CLI for bootstrap, listing, scoped search and original byte ranges. After initial skill installation no per-archive registration is required. Add no host-path-opening MCP tool. Treat internal paths and contents as data and obey client process permissions. Cloud exposure depends on the client/model. Ordinary ChatGPT and Claude attachments did not list .aiarc when this was recorded. Claude Code Desktop local files are a separate interface. [Original (Japanese)](0052-read-attached-archives-in-local-codex.md)

<a id="0053"></a>
### 0053. Install the Codex attachment skill from the app

Expose a one-time per-user install before or after opening an archive. Local-AI and release-candidate builds embed the repository SKILL.md in the signed helper's resources. On explicit action the helper checks the app's XPC identity and installs that fixed resource to ~/.agents/skills/intelligent-archive/SKILL.md. XPC accepts neither arbitrary content nor destination. Prepare the skill in a temporary directory and commit by no-replace rename. Identical installed bytes are already installed. Preserve different contents or links and report conflict. Abort installation if a parent is a link or is writable by anyone other than its owner. Installation runs locally with the current user's rights. [Original (Japanese)](0053-install-codex-attachment-skill-from-macos.md)

<a id="0054"></a>
### 0054. Check and update desktop AI integrations locally

The accessible toolbar link opens AI integrations even without an archive. Compare installed and bundled Codex/Claude versions, then update only on user action using the signed app's files. The Codex XPC helper knows the fixed destination and recorded versions/SHA-256 of prior distributed skills, including build 23's unversioned 0.1.0 by content. Recheck, then atomically replace only a recognized SKILL.md, preserving customizations, links, nearby files and Codex configuration. Claude retains the extension ID and archive_path setting. Read installed version from a known extension manifest and hand the bundled .mcpb to Claude Desktop for consent and migration. The app does not read or write Claude's installed settings. If the location or version is unknown, the app reports that limitation. Users can select a saved package. [Original (Japanese)](0054-update-macos-ai-integrations.md)

<a id="0055"></a>
### 0055. Persist the macOS app's display language

Default the app to English. SwiftUI Settings is accessible from the app menu or Command-comma. Save English/Japanese to app preferences and update open windows. English is the source language, Japanese uses ja.lproj/Localizable.strings, and selected locale/resources drive the app, AppKit panels and menus. Preserve filenames, originals and MCP JSON. Separate system processes, including Finder Services and Quick Look, follow macOS language. Bundle both languages with English fallback. English guides use the English UI names. The Japanese README links to Japanese instructions and screenshots. [Original (Japanese)](0055-macos-app-language.md)

<a id="0056"></a>
### 0056. Sign distributed macOS software and include dependency notices

Pin the chosen Developer ID Application certificate, sign and independently verify nested executables through the outer DMG, require strict codesign verification and a secure Timestamp=, and withhold the final filename if signing or verification fails. Ad hoc signing serves local rehearsal. Generate notices offline from locked Cargo resolution for actually linked macOS arm64 dependencies. Distinguish the GUI/Quick Look/bundled MCP CLI set, Claude extension CLI and all-feature standalone CLI. Include copyrights, license texts and reproducible inventories accessible both on the DMG and after copying the app. Include independent English and Japanese first-use guides at the DMG root, covering launch from Applications and how to change language. Distribution signing needs Apple's timestamp service. Notarization and the product license were separate approval decisions when recorded. [Original (Japanese)](0056-macos-release-signing-and-notices.md)
