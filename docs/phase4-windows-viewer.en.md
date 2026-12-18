# Phase 4 Windows archive viewer

Browse local `.aiarc` files on Windows x64. The viewer uses the Rust Core for reading and .NET Framework Windows Forms for the interface. [Windows application source](../apps/windows) · [Design decision 0013](adr/README.en.md#0013) · [Japanese](phase4-windows-viewer.md)

## Use the viewer

1. Put `IntelligentArchive.exe` and `aiarc_ffi.dll` in the same local folder.
2. Start the executable and choose **Open…** (**Ctrl+O**). You can also supply one archive on the command line, for example `IntelligentArchive.exe "C:\Archives\example.aiarc"`.
3. The list shows 100 entries per page. Press **Ctrl+F** to focus the path filter, type a path fragment, and press **Enter**.
4. Select a row to see its embedded preview on the right. Text previews contain up to 4,096 bytes of plain text. Image previews are PNGs up to 128 pixels on their longest side, including thumbnails generated from JPEG originals. Basic archives open in list view.

## Build from source

On a Mac, install the Rust `x86_64-pc-windows-gnullvm` target and LLVM-MinGW. Run the build script from the repository root. [Cross-build environment (Japanese)](windows.md#クロスビルド)

```sh
./script/build_windows_reader.sh
```

Copy `target/phase4-windows/dist/aiarc_ffi.dll` and the `Viewer.cs`, `ArchiveReader.cs`, and `build-viewer.cmd` files from `apps/windows` into one build folder on Windows. Run `build-viewer.cmd` to compile `IntelligentArchive.exe` with the 64-bit .NET Framework compiler. Running the viewer requires the EXE and DLL.

## Native Windows results

The viewer was built on a fixed NTFS disk on Windows 11 x64, build 22631, at 10:40 JST on December 8, 2026. An independent test program operated the real window and passed **10 of 10 checks**. It checked the open dialog, file list, visible text, and rendered thumbnail. The thumbnail contained the expected colors from the sun and hills in the synthetic source image. [Test source](../tests/windows/ViewerChecks.cs)

| Check | Observed result |
| --- | --- |
| 1. Open a Japanese fixture made on a Mac from the command line | The list contained one row for `スケッチ.txt` and the two displayed lines matched the source, beginning with `スケッチノート`. |
| 2. Switch fixtures using **Open…** | The Windows file dialog switched to the archive containing an image. |
| 3–4. Render the image and select another row | The landscape rendered at 128 × 64 pixels. Selecting the text row switched the preview to its excerpt. |
| 5–6. Page and filter by path | The 128 files appeared on pages of 100 and 28. Filtering for `note-112` returned only `note-112.txt`. |
| 7–8. Open Basic and a damaged preview | Basic listed its files and showed the empty preview state. A corrupt embedded preview produced a preview error while the list remained available. |
| 9–10. Open an empty archive and one with an invalid header | The empty archive listed zero entries. The invalid header produced an error and an empty list. |

The first attempt timed out when the test operated the filename field. After changing the test to locate that control, check its absolute path, and send **Enter**, the full run passed. On the Mac, the returned logs and hashes were checked against the two PNG dimensions and the EXE's PE format and target CPU. The application was tested on the one Windows environment above. Explorer preview pane integration was investigated as a design option. The implemented preview runs in the viewer.

The Mac workspace passed formatting, all-features Clippy, and the release build. All 51 default tests passed. This run excluded the HTTP test that starts a separate local TLS environment.

## Repeat verification

Use the retained evidence ZIP to check the previous results without reconnecting to Windows. The ZIP is a local verification artifact.

```sh
python3 tests/windows/check_viewer.py --evidence docs/internal/evidence/phase4-windows-viewer-2026-12-08.zip
```

For a new native run, build the DLL and prepare the Finder fixtures and the CPython 3.13.17 x64 embeddable distribution used in the SDK test. `python3 tests/windows/viewer_package.py` checks the input hashes and produces the test kit. On Windows, start `target/phase4-windows/windows-kit/START-VIEWER.cmd`, then pass the results ZIP from that folder to `python3 tests/windows/check_viewer.py`. [macOS fixture setup](phase2.en.md) · [Test kit builder](../tests/windows/viewer_package.py)

| Local artifact | SHA-256 |
| --- | --- |
| `target/phase4-windows/IntelligentArchive-windows-x64.zip` (1,086,695 bytes) | `2480fdb960807299059e22a05a4938725479e5c35b7a15f35d2fb3e3a419e46c` |
| `IntelligentArchive.exe` built on Windows | `bca20e6525b1358b41aa228cd6730e11e997d1cd19ede47ef7796bf1b34b47be` |
| `aiarc_ffi.dll` cross-compiled on Mac for Windows x64 | `ad4ef8518b333232abc56e42a0834938f2b56e218dae833cf7468fa53a095e2e` |
| Retained verification ZIP | `e557bbbcce2934d026ed40c3c81e2808c33774e1905ba8c31d90548745e5e93d` |
