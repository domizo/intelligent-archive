# Create an `.aiarc` using the Finder service

English · [日本語](phase5-finder-service.md)

Open the updated macOS app once. In Finder, select up to 256 files or folders, right-click, and choose **Services → Compress to .aiarc**. The Japanese menu shows **.aiarc に圧縮**. If the action is missing, enable it in **System Settings → Keyboard → Keyboard Shortcuts → Services**. [Apple’s guide to using Services (Japanese)](https://support.apple.com/ja-jp/guide/mac-help/mchlp1012/27/mac/27)

Review the compression setting and filename in the archive creation dialog and select **Create**. If all selected items are in the same folder, the folder picker opens there. Select **Use This Folder** to create the archive. The default name for a multi-item selection is `Archive.aiarc`. When selecting items in different folders, such as Finder search results, choose a destination.

For a multi-item selection, each item keeps its name at the archive root. The app rejects name collisions, overlapping input trees, symbolic links, output inside the input folder, and existing output names. The existing Writer creates Basic or Preview archives and preserves the format and the storage layout for single-item selections.

## Verification results

On December 9, 2026, Finder on macOS 26.6.2 arm64 was used to select a synthetic file and a folder with a Japanese name. Selecting **Compress to .aiarc** from the actual context menu opened the creation dialog, and the macOS folder picker opened in the source folder. Confirming the destination created `Archive.aiarc` in that folder. Full verification passed, and the two extracted files matched the originals byte for byte. The previous app association was checked after testing.

In the first live test, App Sandbox denied a read-only open of `/Users`, an ancestor of the selection. After correcting macOS path handling, the live test passed with the same permissions. Regression tests also included a parent folder with traverse-only access and a symbolic link in an intermediate path component. [Implementation and security design (Japanese)](adr/0038-finder-compression-service.md)

Finder displayed the English menu item during live testing. Bundle language-selection tests returned **Compress to .aiarc** in English and French environments and **.aiarc に圧縮** in Japanese. The Xcode Release build, strict signature verification, 16 Swift app model checks, 48 Quick Look snapshots, Rust formatting, Clippy, and the Rust release build passed. The Rust workspace had 67 passing tests, with one standalone test excluded from the standard run.
