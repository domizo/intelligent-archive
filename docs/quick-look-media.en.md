# Preview images, video, and text in the macOS app and Finder

English · [日本語](quick-look-media.md)

In the macOS app, open an `.aiarc` and select a file in the list or in the **Search paths** results. In Finder, select an `.aiarc`, press Space, and choose a file in the Quick Look list. Both show images and text in the right pane and let you play, pause, and seek through video. Switching items or closing the preview stops playback and reads for that video. Existing Basic 0.1 archives open as they are. [Image and video design (Japanese)](adr/0043-quick-look-original-media.md) · [Original text preview design (Japanese)](adr/0047-macos-original-text-preview.md) · [Search and preview in the app](phase2.en.md#search-and-preview-in-the-app)

Quick Look shows the first 48 entries. Each click on **Show More** appends up to 48 entries and scrolls to the added section. The earlier entries remain selectable. Metadata reads have a size limit. [Pagination design and Finder verification (Japanese)](quick-look-pagination.md)

JPEG, PNG, HEIC, and HEIF images are displayed at up to 2,048 pixels on the long edge. Video supports self-contained MP4 and MOV files with codecs available in macOS AVFoundation. Source images are limited to 32 MiB, 16,384 pixels per edge, and 64 million pixels overall. Video files can have up to 16 tracks. Video frames are limited to 4,096 pixels per edge and 4,096 × 2,304 pixels overall. Each Rust range read has a limit of 1 MiB returned, 3 MiB of chunk processing, 4,096 chunk references, and 750 ms. Video reads proceed in 256 KiB increments. The player can read ahead as needed.

Before previewing a selected original, both the app and Quick Look validate the archive metadata under the same limits. Metadata input is limited to 1 MiB. [Finder read limits (Japanese)](phase2-bridge.md#finderの読み取り予算)

## Supported text formats

The preview displays up to the first 64 KiB of the original as plain text. UTF-8 works with or without a byte order mark (BOM). UTF-16 requires a BOM in either byte order. Empty files are identified as empty. When a file exceeds the limit, the interface labels the preview as an excerpt and drops any incomplete trailing character. Invalid encodings and binary control characters make a file ineligible for original text preview.

| Type | Supported extensions or filenames |
|---|---|
| Documents and logs | `txt`, `text`, `md`, `markdown`, `rst`, `log` |
| Tables, data, and configuration | `csv`, `tsv`, `json`, `jsonl`, `ndjson`, `yaml`, `yml`, `toml`, `xml`, `ini`, `conf`, `cfg`, `properties` |
| Source code and markup | `rs`, `py`, `swift`, `c`, `h`, `cpp`, `js`, `ts`, `css`, `html`, `htm`, `sh`, `go`, `java`, `sql` |
| Filenames without extensions | `README`, `LICENSE`, `COPYING`, `AUTHORS`, `CHANGELOG`, `NOTICE` |

Extension and filename matching is case-insensitive. HTML and similar formats are shown as plain text with their source markup. [Text preview in the app and Quick Look](phase2.en.md#original-text-preview)

## Initial Finder verification on build 5

On December 9, 2026, testing used macOS 26.6.2 (25G83), Apple Silicon, APFS, and Xcode 27.2. Ad hoc–signed build 5 replaced the existing Finder test app, and build 3 was set aside locally. The input was a Basic 0.1 archive created by the earlier CLI without embedded previews. The test folder contained only the `.aiarc`, with no separate source copies of the synthetic images or videos.

| Finder action | Result |
|---|---|
| Press Space to open Quick Look | A Basic 0.1 summary appeared with a list of five entries. |
| Click the PNG and JPEG entries | The right pane switched to each test image. Extension logs confirmed that it decoded the 1,800 × 1,000 PNG and the 1,600 × 960 JPEG. |
| Play, pause, and seek in the MP4 | The standard controls played the video and the timeline advanced. After pausing and seeking to 19 seconds, the synthetic on-screen timecode showed `00:00:19.000`. |
| Switch to the MOV, seek, play, and close | The video jumped to 11 seconds and played from there. Extension logs confirmed that MP4 reads stopped when switching to MOV and MOV reads stopped when closing Quick Look. |

Both videos are 24-second H.264/AAC files. The MP4 stores metadata at the end and the MOV at the beginning. AVFoundation received nearly all the bytes of these short samples during playback. Playback read the original video directly from the archive without extracting it. Finder audio output was muted during verification.

- The test archive SHA-256 was `ec8b4b4b070cdad4db608812c1092113fb1b9a19388b979be6974588d88fff3e` before and after the test.
- The extension executable used by Finder had SHA-256 `2ccb4190f37092bb593c4efe0301c2dd24315829b248b1030bc35e10b77cf417`.

## No-write and regression tests

The same Swift adapter and Rust Reader ran in a process with file writes and network access blocked. After confirming that writes to the temporary directory were denied, the test verified the Basic summary (0 B of original DATA), decoded two images, and checked two videos. Each video produced a frame at 0.500 seconds after playback began and at 19.250 seconds after seeking to 19 seconds. The temporary directory stayed empty, and the archive SHA-256 was unchanged. The test covered extraction by the app. macOS-managed display caches were outside the measurement scope. [Adapter test script](../tests/macos/run_quicklook_media_checks.sh)

| Test | Result |
|---|---|
| Rust formatting, Clippy, workspace tests, and release build | All gates passed. 81 tests passed and one existing test was excluded. Coverage included range reads in a fixed Basic 0.1 fixture, rejection of out-of-range requests, cancellation, replacement with another archive, and corrupt original DATA. |
| Xcode Release, signature checks, and registration on the test Mac | Passed. |
| Finder model and initial Quick Look snapshots | 16 model checks and 48 Quick Look snapshots passed. |
| Quick Look regression | Seven fixtures read 0 B of original DATA on initial display. Eight offscreen renders, including a corrupt header case, and seven system thumbnails passed. |

HEIC, HEIF, and other supported codecs were outside the scope of this Finder test. Distribution signing, notarization, and publication were tracked separately. [Development status (Japanese)](status.md)
