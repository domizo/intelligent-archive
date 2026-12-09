# Phase 2 macOS app and Finder

English · [日本語](phase2.md)

Phase 2 verification ran on December 8, 2026, on an Apple M3 Max with macOS 26.6.2 and local APFS storage. The SwiftUI and AppKit app and both Quick Look extensions use the same Rust Reader. Local version 0.2.0, build 2, was installed at `~/Applications/Intelligent Archive.app`.

**Phase 2 complete. All 9 tasks and all 3 Finder acceptance tests passed.**

Additional tests on December 9, 2026, installed build 5 and used Finder to enlarge images and play and seek through video from an existing Basic archive. [Supported formats, no-write tests, and Finder results](quick-look-media.en.md)

Build 7 added **Show More** to load 48 entries at a time. The initial and subsequent listings read metadata. Image and video reads begin when an item is selected. [Finder verification for entry 49 and beyond, and initial display comparisons (Japanese)](quick-look-pagination.md)

Use Finder Quick Look to browse the list, load more entries, and preview a selection. Use the macOS app to search file names and paths. [Design decision for search in the app (Japanese)](adr/0046-macos-search-and-media.md)

## Search and preview in the app

Double-click an `.aiarc` in Finder or select it with **Open** in the app. In the left pane, enter part of a filename or folder name in **Search paths** to filter the archive’s relative paths. The search ignores case and treats composed and decomposed Unicode forms equivalently. It uses archive metadata and works without an AI model or a search index. Use the page controls when more results are available.

Select one supported file from the list or search results. The right pane shows images, text, and PDFs. For video, it provides playback, pause, and seek controls. These previews work with existing Basic archives without extracting the original files. The details pane also shows supported embedded thumbnails and text excerpts. [Preview formats and limits](quick-look-media.en.md) · [PDF page preview](#pdf-page-preview)

### Window-sized previews and selective extraction

Images retain their aspect ratio and fit the available width and height as you resize the window or the right details pane. Select a file and click **Preview Only** beside its name in the right pane to expand the preview within the same window. The expanded view shows supported images, video, text, PDFs, and embedded previews. For an unsupported file, it shows the filename, size, and extension when present. Video playback, pause, and seeking also work in this view.

In **Preview Only**, press ← or → to go to the previous or next file. Press ↑ or ↓ to go to the first or last file. The toolbar also provides **Previous Preview** and **Next Preview**. Navigation follows list order, skips folders, and crosses page boundaries. With an active path search, it stays within the search results. Navigation stops at either end. Select **Back to List** or press Esc to return to the list with the last viewed file selected.

To extract items, select them in the list and click the blue **Extract Selected** button. In the dialog, choose the destination parent folder and enter a new folder name. [Design decision (Japanese)](adr/0048-macos-window-preview.md)

#### Live verification on build 16

On December 9, 2026, a Basic 0.1 fixture was opened on Apple Silicon with macOS 26.6.2 (25G83). The app executable’s SHA-256 was `ebb7c908215df3c5a1db5e30265ed7844e47363b5e9c44d0ef27ba8bf91ee8fd`.

| Action | Verified result |
|---|---|
| Image | After selecting `049-Color-bars.png`, enlarging and restoring the window changed the rendered image area. **Preview Only** collapsed the list, and Esc restored it with search term `049` and the image selected. |
| Video | `097-Tail-metadata.mp4` was paused at 12 seconds. Entering **Preview Only** and returning with **Back to List** preserved the selection and the position at 12.0 seconds. Seeking to 19 seconds and playing worked in the expanded view. |
| Extraction | The blue **Extract Selected** button opened a dialog for one selected file. **Destination** and **New Folder Name** appeared, and the dialog was canceled. |

#### Automated rendering and playback checks

The app was rendered offscreen and the display area of `049-Color-bars.png` (1,800 × 1,000 px) in a Basic archive was measured. Increasing window height from 490 to 700 points changed the rendered image from 989 × 549 to 1,331 × 739 pixels. At a fixed height of 950 points, reducing width from 1,400 to 840 points changed it from 1,331 × 739 to 771 × 429 pixels. The aspect ratio in all cases was between 1.797 and 1.802.

In a separate offscreen test, `097-Tail-metadata.mp4` was paused at 12 seconds and switched between the list and expanded preview. Both directions preserved the selection, the same AVPlayerView and player, and the 12-second position. The expanded view could seek to 19.25 seconds and play from there.

The Rust workspace had 85 passing tests and one existing exclusion. Finder passed 48 snapshots across six fixtures, and the app passed 16 model checks. Formatting, Clippy, and Rust and Xcode Release builds passed. App and Quick Look image and video previews and the app’s original text preview were retested with writes and network access blocked. The temporary folder stayed empty. [Model checks](../tests/macos/run_finder_checks.sh) · [No-write tests](../tests/macos/run_app_media_checks.sh)

After installation, all seven Quick Look initial display tests read 0 B of original DATA. Eight offscreen renders and seven system thumbnails also passed. [System checks](../tests/macos/run_system_checks.sh)

#### Live verification of the right pane and keyboard controls on build 17

An existing Basic 0.1 archive was opened on Apple Silicon with macOS 26.6.2 (25G83). The app executable’s SHA-256 was `16ccbd75a0198930df0736e849bb124cd1af7c53bfb041c09df31783ad26ea1f`.

| Action | Verified result |
|---|---|
| Button location | Selecting `049-Color-bars.png` showed **Preview Only** beside its name in the right pane. |
| Navigate in list order | Pressing ← on `049-Color-bars.png` stayed at the first item. Pressing → moved to `050-Test-pattern.jpg`, then skipped 46 text entries to reach `097-Tail-metadata.mp4`. With the video play button focused, → switched to the start of `098-Front-metadata.mov`. Pressing → again stayed at the end. Pressing ← returned to `097`, and **Previous Preview** moved to `050`. Esc returned to the list with `050` selected. |
| Navigate search results | Opening `097` from the `metadata` results and pressing ← stayed on the first result. Pressing → moved to `098`. Esc preserved the query and the selection of `098`. In the regular search field, pressing ← kept the focus in that field. |

#### Automated preview navigation checks

All 19 app model checks passed. The three added checks covered skipping text entries and folders named with image extensions, crossing pages without images while preserving the search results, navigating across pages in both directions, and stopping at the beginning and end. Canceling navigation preserved the original selection and page. Starting a new search prevented old navigation results from being applied. PNG and JPEG rendering, MP4 and MOV playback and seeking, and original text previews passed again with writes and network access blocked. The Rust workspace had 85 passing tests and one existing exclusion. [Model checks](../tests/macos/run_finder_checks.sh) · [No-write tests](../tests/macos/run_app_media_checks.sh)

After installation, seven initial displays with 0 B of original DATA reads, eight offscreen renders, and seven system thumbnails passed. [System checks](../tests/macos/run_system_checks.sh)

#### Navigation across all files and the first and last entries

Build 18 was installed on Apple Silicon with macOS 26.6.2 (25G83). The app executable’s SHA-256 was `982004a9e0df896cb5cd2498f267f7302286019919da935ec69ed818e9d6ac2b`. The checks used the same Xcode-built executable and a Basic 0.1 fixture, `All-File-Preview.aiarc`, containing 107 entries.

| Action | Verified result |
|---|---|
| Text and adjacent files | Opening the expanded preview for `001-First.txt` showed the fixture text “先頭のファイルの本文です。” (“This is the body of the first file.”). Pressing ↑ stayed on the first file. Pressing → displayed `002-Preview.png`, then `003-Movie.mp4`. |
| Last entry and unsupported content | With the video player focused, ↓ skipped the trailing folder and reached `106-Last.bin` on page 2. The app showed the filename, size of four bytes, and `bin` extension. Pressing → or ↓ stayed on the last file. Pressing ↑ returned to the first. After pressing ↓ again and closing with Esc, page 2 showed `106-Last.bin` selected and **Preview Only** in the details pane. |
| First and last search results | Among 101 results for `Text.txt`, ↑ and ↓ displayed `005-Text.txt` and `105-Text.txt` across pages. Esc returned to page 2 and preserved the query and the selection of `105-Text.txt`. |

All 21 app model checks passed. They verified navigation through images, text, and binaries without content previews, as well as crossing folder-only pages in both directions. They also verified the first and last entries before and after filtering, stopping at the ends, and restoring the page and selection on return to the list. Canceling a navigation request preserved the original page and selection. A new search started during navigation displayed the new results. [Model checks](../tests/macos/run_finder_checks.sh)

PNG and JPEG rendering, MP4 and MOV playback and seeking, and original text previews passed again with writes and network access blocked. The temporary folder stayed empty. The Rust workspace had 85 passing tests and one existing exclusion. Formatting, Clippy, and the Rust and Xcode Release builds passed. [No-write tests](../tests/macos/run_app_media_checks.sh)

After installation, build 18 in Applications was confirmed as the default `.aiarc` app. Quick Look passed seven initial displays with 0 B of original DATA reads, eight offscreen renders, and seven system thumbnail checks. Requests from a separate process confirmed that the installed extension rendered the views. [System checks](../tests/macos/run_system_checks.sh) · [Cross-process verification](../tests/macos/check_system_preview.py)

### PDF page preview

Open an `.aiarc` in the app and select a PDF from the list or search results to see a page in the right pane. Click **Preview Only** to fit the page to the expanded view in the same window. Use **Previous PDF Page** and **Next PDF Page** above the document to change pages. A label such as **Page 1 / 3** shows the current page and the total. The previous and next buttons are disabled at the first and last pages, respectively. In **Preview Only**, the ←, →, ↑, and ↓ keys still navigate between files. [PDF preview design (Japanese)](adr/0049-macos-pdf-preview.md)

Preview supports displayable PDFs up to 32 MiB with 1–5,000 pages. It opens the archived PDF in memory and renders the selected page on a white background. For a PDF that requires a password to open, is corrupt, or exceeds the limits, the app shows file information or a preview error.

#### Automated PDF preview verification

The app model used path search to select a three-page PDF in a Basic 0.1 archive with no embedded previews. With writes and network access blocked, it rendered pages 1, 2, 3, and 1 in sequence. It checked the portrait, 90-degree-rotated landscape, and square dimensions, the white background, and the colors, drawing positions, and ratios of filled areas in the synthetic source. It rejected an out-of-range page, a corrupt PDF, a PDF locked for viewing, and a PDF one byte over 32 MiB. Deselecting the file released the preview. The temporary directory stayed empty and the archive SHA-256 matched before and after testing. [No-write test](../tests/macos/run_app_media_checks.sh)

Image rendering, video playback and seeking, text preview, and Quick Look pagination passed regression tests. The Rust workspace had 85 passing tests and one existing exclusion. Formatting, Clippy, and the Rust and Xcode Release builds passed.

The synthetic fixture uses ReportLab. After building the Xcode Release configuration, run these commands from the repository root.

```sh
cargo build --release --locked -p aiarc-cli
python3 tests/macos/make_pdf_preview_fixture.py target/phase2/pdf-preview-case
bash tests/macos/run_app_media_checks.sh target/phase2/pdf-preview-case/Basic-PDF-Preview.aiarc --pdf
```

#### Live PDF preview verification on build 20

On December 9, 2026, build 20 was installed on Apple Silicon with macOS 26.6.2 (25G83) and APFS. The app opened a synthetic Basic 0.1 archive.

| Action | Verified result |
|---|---|
| Details pane | Selecting the PDF displayed the portrait first page. **Next PDF Page** displayed the 90-degree-rotated landscape second page. |
| Preview Only | The expanded preview retained the second page. The third page was square and the next-page button was disabled. Clicking the previous-page button twice returned to page 1 and disabled that button. All three pages retained the original shapes’ proportions. |
| Return to the list or switch files | Pressing Esc on page 2 returned to the details pane with the same page. In the expanded view, → moved to `002-Notes.txt`. Pressing ← reopened the PDF on its first page. |

The signed app executable’s SHA-256 was `8ddef098323d5cd24bb5c736f3d920157db1764a3a41518c9283f9ec89bf5b61`. The synthetic archive’s SHA-256 remained `4e007cbdfffba3b472f119ea5f86b50693f86f5cc5d3aecc1430509ef0c6c5e3` before and after the no-write test.

Existing PNG, JPEG, video, and text regression tests passed. Seven Finder summaries read 0 B of original DATA. Eight offscreen renders, seven system thumbnail checks, and system IPC with the Quick Look extension in its usual installation location passed. Rust formatting, Clippy, and the release build passed. The workspace had 85 passing tests and one existing exclusion. [System checks](../tests/macos/run_system_checks.sh)

### Original text preview

In the app, select text from the list or **Search paths** results. In Quick Look, select it from the list. The preview shows up to the first 64 KiB. It reads text such as `.txt`, Markdown, CSV, and JSON in UTF-8 with or without a BOM, or UTF-16 with a BOM. HTML and Markdown appear with their markup as plain text. [Supported filenames and encodings](quick-look-media.en.md#supported-text-formats) · [ADR 0047 (Japanese)](adr/0047-macos-original-text-preview.md)

#### Live verification on build 15

On December 9, 2026, a 58-entry synthetic Basic 0.1 archive and the existing fixed fixture were opened on Apple Silicon with macOS 26.6.2 (25G83) and APFS.

| Entry point | Verified action |
|---|---|
| Finder Quick Look | Displayed the Japanese and English text in `001-英日メモ.TXT`. **Show More** expanded the list from 48 to 58 entries. The preview showed the literal text `# 49件目のメモ` and the English text in `049-続きのメモ.md`. The preview of `054-Long.txt` indicated that it displayed the first 64 KiB. |
| macOS app | Opened the same archive with **Open** and selected `001-英日メモ.TXT` in the list. Entered `049` in **Search paths**, selected the result, and verified the same Japanese and English Markdown text. |
| Existing Basic fixture | Selected `docs/a.txt` in Finder and in the app and verified `hello`. The input was the existing [Basic 0.1 fixture](../fixtures/basic-0.1.aiarc). |

The executable SHA-256 values were `0c3c57456e949e16f054993db3920693b7f057f7d41136ee6b0805d16bde0772` for the app and `ef41ca2c58503005e52f34272d7bc499747b70c40ac359e7edbf5f3146af8300` for the Quick Look extension.

#### Automated verification

The 58-entry Basic 0.1 fixture had no embedded previews. With all file writes and network access blocked, the initial Quick Look summary read 0 B of original DATA. Listing fetched entries 1–48 and 49–58. The test verified mixed Japanese and English text, Markdown, empty files, UTF-8 with a BOM, UTF-16LE and UTF-16BE with a BOM, and HTML source. Long UTF-8 and UTF-16 appeared as excerpts with incomplete trailing characters removed. Invalid UTF-8 and binary content with control characters were rejected. The app model found Markdown by path, previewed the selection, and cleared the preview when the item was deselected.

The temporary folder stayed empty and the archive SHA-256 remained `7e6f0318fd0430a242cffa1da9a3213c02504359f65b61ad99d3bb8f6094c37c` before and after testing. The Rust workspace had 85 passing tests and one existing exclusion. Formatting, Clippy, and the Rust and Xcode Release builds passed. [Synthetic fixture generator](../tests/macos/make_text_preview_fixture.py) · [No-write test](../tests/macos/run_app_media_checks.sh)

Under the same no-write restrictions, PNG and JPEG rendering and MP4 and MOV playback and seeking were verified again in the app and Quick Look. Video frames were obtained at 0.500 and 19.250 seconds. The temporary folder stayed empty. [App tests](../tests/macos/run_app_media_checks.sh) · [Quick Look tests](../tests/macos/run_quicklook_media_checks.sh)

Live system checks captured seven summaries with 0 B of original DATA reads under the no-write restriction. Eight offscreen renders and seven 256 × 256 system thumbnails passed. The existing 48 snapshots across six Finder fixtures and 16 app model checks passed too. [System checks](../tests/macos/run_system_checks.sh) · [Model checks](../tests/macos/run_finder_checks.sh)

On the same 2,000-entry Basic archive, build 15 had a median of 293.090 ms between requesting Quick Look and rendering the summary (245.952–354.728 ms). All five trials finished within 500 ms. The request client and extension processes restarted for each trial, with the OS cache preserved. The median from extension setup to rendering was 46 ms. Each initial read fetched 170,643 B. [Benchmark script](../tests/macos/check_system_preview.py)

Run the commands from the repository root after building the Xcode Release configuration. Use a new directory name for the output.

```sh
cargo build --release --locked -p aiarc-cli
python3 tests/macos/make_text_preview_fixture.py target/phase2/text-preview-case
bash tests/macos/run_app_media_checks.sh target/phase2/text-preview-case/finder/Basic-Text-Preview.aiarc --text
```

### Additional live verification

On December 9, 2026, build 14 was installed on Apple Silicon with macOS 26.6.2 (25G83) and APFS. The test used a 99-entry Basic 0.1 archive.

| Entry point | Verified action |
|---|---|
| Finder Quick Look | The first 48 entries were displayed without a search field or **Paste** button. **Show More** expanded the list to 96 and then 99 entries. The PNG at entry 49 was displayed, and the MP4 at entry 97 played after seeking to 19 seconds. |
| macOS app | Typing `049` in **Search paths** found the PNG at entry 49. Entering `metadata` narrowed the list to the MP4 at entry 97 and the MOV at entry 98. The MP4 played after seeking to 19 seconds and the MOV after seeking to 11 seconds. Closing and reopening the window showed the 99-entry list with the previous selection and player cleared. |

The installed executable SHA-256 values were `84e56bf3cf725db146743026a37b8c17a5fe82d062280d12c1a9547852b8679e` for the app and `1383a26c155e5a27fe171cf3fddce5e98c8522a78a4c9fc8a2e97993554cd554` for the Quick Look extension. The extension executable no longer contained the old search function `ia_quicklook_search`. [C ABI compatibility (Japanese)](phase2-bridge.md)

With file writes and network access blocked, the app’s search results displayed a 1,800 × 1,000 PNG and a 1,600 × 960 JPEG. MP4 and MOV produced frames at 0.500 seconds after playback began and at 19.250 seconds after seeking. Rapid reselection, multiple selection, and resetting selection and the list after clearing the search also passed. The temporary folder stayed empty. The archive SHA-256 was `d11bf2113642300695c67da0395cef58461bd36439a8f39832838653ad7cc9fa` both before and after the test. [No-write test](../tests/macos/run_app_media_checks.sh)

Finder model verification passed 48 snapshots across six fixtures, and 16 app model checks passed. A mixed-case query found `note-126.txt` beyond the app’s first 100 entries. [Model checks](../tests/macos/run_finder_checks.sh)

The Quick Look no-write test verified listings of entries 1–48, 49–96, and 97–99, and cancellation of an additional page request. Initial display read 0 B of original DATA. Selecting items displayed the same PNG and JPEG and yielded MP4 and MOV frames after seeking to 19.250 seconds. The temporary folder stayed empty. [Quick Look no-write test](../tests/macos/run_quicklook_media_checks.sh)

On a 2,000-entry Basic archive, build 14 took a median of 308.769 ms from the `QLPreviewView` display request to rendering the summary (281.402–357.544 ms). All five trials finished within 500 ms. The request client and extension processes restarted for each trial, with the OS cache preserved. The median from extension setup to summary rendering was 39 ms. Each initial read fetched 170,643 B of metadata. [Benchmark script](../tests/macos/check_system_preview.py)

After installation, seven initial displays under the no-write restriction read 0 B of original DATA. Eight offscreen renders and seven 256 × 256 system thumbnail checks passed. The Rust workspace had 85 passing tests and one existing exclusion. Formatting, Clippy, and the Rust and Xcode Release builds passed. [System checks](../tests/macos/run_system_checks.sh)

## Finder acceptance tests

| Action | Verified in Finder |
|---|---|
| Show icons | The user saw the green AIARC thumbnail for `preview-1.aiarc`. The system API returned a final 256 × 256 thumbnail for all seven fixture types and displayed embedded artwork for fixtures that included it. |
| Double-click | Double-clicking the same file opened the app with a list containing `docs/a.txt`. LaunchServices resolved the app as the default handler for the archive UTType. |
| Press Space | The initial live test failed to show the list. The fix retained the root view handed to Quick Look and updated its content. A request from another system process confirmed that the installed extension read 673 B, rendered the summary in 22 ms, and notified the host that loading had finished. With the fixed build, the user selected `03-Text.aiarc`, pressed Space, and saw `スケッチ.txt` and its content “スケッチノート” (“Sketch notes”). |

## App and compatibility

The app supports dragging in files and folders, Basic and Preview profiles, three compression levels, progress and cancellation, statistics after archive creation, path search, pagination, and selective extraction of multiple items. Creation and extraction write to a new output name in a parent folder chosen in the dialog. Verifiable originals can still be retrieved when a preview fails. Invisible characters in filenames are escaped for display, while the original path and selection ID are retained. All 11 Swift app model checks using the Rust library passed. [Swift tests](../tests/macos/FinderChecks.swift) · [FFI contract and safety (Japanese)](phase2-bridge.md)

Embedded image generation downsizes PNG and JPEG to static PNG at up to 128 pixels on the long edge. Embedded text is UTF-8 and limited to 4,096 B. The preview index holds up to 128 entries and records file ID, original digest, type, dimensions, location, generator, status, and the payload range and digest. The existing Phase 1 CLI verified the structure and full contents of new Preview archives and restored every original path and byte. [Format specification (Japanese)](../spec/format-0.1.md) · [Preview format and large-fixture tests (Japanese)](phase2-preview.md)

## Rendering and I/O

**The median time from a Quick Look display request to the first summary was 173.418 ms (five trials, 166.172–216.282 ms).** All five trials met the 500 ms specification target under these fixed conditions. The test matched the time of the live test host’s request to QLPreviewView with the installed extension’s summary display event using the same monotonic clock. For each trial, the 679 B fixed fixture was copied to a new file and both the client and extension processes were restarted. The OS cache was preserved. Median processing time in the extension was 24 ms. Timing from the instant Space was pressed in Finder was outside the measurement scope. [Benchmark script](../tests/macos/check_system_preview.py)

Core I/O was measured at the real file’s ReadAt boundary. An additional sandbox blocked all file writes. The test confirmed that writes were denied, then retrieved all seven summaries. Each read 0 B of original DATA and left the temporary directory empty. Thumbnail caches managed by the OS were outside the scope of the write restriction test.

| Synthetic fixture | Actual bytes read | Initial offscreen render |
|---|---:|---:|
| Preview with an image and many entries | 30,474 B | 38.08 ms |
| Basic with 1 GiB logical size and an empty file | 4,569 B | 9.59 ms |
| Japanese text | 770 B | 11.03 ms |
| Empty archive | 300 B | 5.91 ms |
| Unsupported binary | 591 B | 5.58 ms |
| Derived data with a digest mismatch | 673 B | 7.10 ms |
| Archive with 8 GiB of RAW original data | 485,054 B | 5.63 ms |

Each offscreen result is one run per fixture in the same process. It includes the extension controller’s setup, layout, and initial render time, with PNG saving excluded. A separate fixture with a corrupt header rendered the diagnostic view in 9.55 ms. The 8 GiB fixture was created using a sparse file. An independent full read of the original data confirmed the BLAKE3 digest. Quick Look bounds initial work to 48 listed items, one representative item, 1 MiB of metadata, 4 MiB of total I/O across at most 64 reads, and 750 ms. Time is checked at processing boundaries. [Large-fixture benchmark conditions (Japanese)](phase2-preview.md)

## Build, install, and retest

The app was built with Xcode 27.2, Rust 1.100.1, and arm64. The Xcode project targets macOS 14.0 at minimum. A launch test on an actual macOS 14 installation remains separate. Run these commands from the repository root. If the app is already installed, you can skip the initial copy.

```sh
./script/build_and_run.sh --build
product="$PWD/target/macos/DerivedData/Build/Products/Release/Intelligent Archive.app"
app="$HOME/Applications/Intelligent Archive.app"
mkdir -p "$HOME/Applications"
test ! -e "$app" && ditto "$product" "$app"
codesign --verify --deep --strict "$app"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$app"
open "$app"
pluginkit -m -A -D -v -i org.intelligentarchive.local.viewer.preview
pluginkit -m -A -D -v -i org.intelligentarchive.local.viewer.thumbnail
```

The shared Xcode scheme is `Intelligent Archive`. Run builds and launches the app. The Rust target uses a dedicated Cargo output directory inside the Xcode build and targets macOS 14 for the Rust and C dependencies. The app and extensions are signed locally with ad hoc signatures. The extensions have App Sandbox only. The app additionally has read/write access to user-selected files. Signing and registration measurements and SHA-256 values were recorded as evidence. When rebuilding from current sources, use the current child identifiers in the `pluginkit` commands above. [Distribution identifiers (Japanese)](adr/0037-macos-distribution-identifiers.md)

```sh
bash tests/macos/run_finder_checks.sh
# Optional 8 GiB test. Use a fresh filename for the output.
cargo run --offline --locked --release -p aiarc-core --example large_preview_fixture -- "$PWD/target/phase2/finder-samples/07-Large.aiarc"
bash tests/macos/run_system_checks.sh
python3 tests/macos/check_system_preview.py build
python3 tests/macos/check_system_preview.py benchmark
```

Use Finder’s icon view for the generated fixtures. Select the image, Basic, and text samples and press Space to open them in Quick Look. Double-click the same samples to check the app statistics and list. If Finder shows generic icons, check the icon preview setting in Finder’s view options. The app’s Quick Look extensions also appear in **Login Items & Extensions** in System Settings.

## Regression and security

On macOS, formatting, Clippy, and the release build passed. All 34 tests passed in the standard workspace and all 34 with default workspace features disabled. All 21 standalone Core tests passed with image generation disabled. Tests called the final library from C11 and Swift, canceled creation and selective extraction of 64 MiB mid-operation, and verified that neither unpublished output nor staging data remained. Three existing filesystem fault tests also passed. Fuzzing preview indexes and payloads for 61 seconds processed 2,664,143 inputs with zero crashes. Two lockfiles were checked against a local RustSec database, and cargo-deny recorded four classes of duplicate dependency warnings.

Earlier measurements cover Phase 1 Core CI on three OSes. The app, extensions, and new Core were tested on macOS arm64 for this phase. Nine test executables were also cross-built for Windows x64, with Windows execution outside this measurement. At the Phase 2 checkpoint, distribution identifiers, signing, notarization, publication, and the start of Phase 3 required separate approval. [Phase 1 CI results (Japanese)](r06.md)
