# Prepare the macOS app and Quick Look for distribution

English · [日本語](macos-app-distribution.md)

On December 9, 2026 (JST), a Release archive of `Intelligent Archive.app` 0.2.0 (build 2) and the bundled Quick Look extensions was built on macOS 26.6.2 arm64 with Xcode 27.2. The target was Apple Silicon with macOS 14.0 or later. This rehearsal used local ad hoc signing. Developer ID signing, notarization, and another Finder test with the signed app followed separate approval. [Distribution and signing preparation (Japanese)](release-distribution-signing.md)

## Live verification results

| Component | Local identifier used in this test | Verified entitlements | Path detections before and after remapping |
|---|---|---|---:|
| App | `org.intelligentarchive.local.viewer` | App Sandbox, read/write access to user-selected files | 72 → 0 |
| Quick Look preview | `org.intelligentarchive.local.viewer.preview` | App Sandbox | 22 → 0 |
| Quick Look thumbnail | `org.intelligentarchive.local.viewer.thumbnail` | App Sandbox | 22 → 0 |

The counts represent occurrences of the beginning of the home-directory path in each executable. All three signatures included Hardened Runtime from the Release configuration, and the signed entitlements matched the project plists. After checking the default build for paths, the rehearsal applied path remapping to Swift, Rust, and C/C++. The scan found zero matches across all rules in UTF-8 and both byte orders of UTF-16. All 32 files passed the path scan, including ZIP metadata. The app inside the `.xcarchive` and the app extracted from the ZIP both passed `codesign --verify --deep --strict`. All three executables were byte-for-byte identical before and after ZIP extraction.

The rehearsal ZIP had SHA-256 `6d3ccbc4cabb1f7b4351b8af9adaa6f702da1a15d1570fb7670f8f6ff17a5e55`. It was retained for archive structure and local signature checks. The sandboxed run of `syspolicy_check notary-submission` produced no result and was stopped. Gatekeeper’s distribution verdict was left for the formally signed and notarized artifact.

## Reproduce the local rehearsal

Run these commands from the repository root with Xcode and the existing Rust toolchain and dependency cache. The overrides apply to this archive build. The Xcode project defaults stay in effect for other builds.

```sh
root="$PWD"
mkdir -p "$root/target/phase5-distribution-signing"
out=$(mktemp -d "$root/target/phase5-distribution-signing/macos-app-rerun.XXXXXXXX")
export CARGO_NET_OFFLINE=true
export CARGO_PROFILE_RELEASE_DEBUG=0
export CARGO_TARGET_AARCH64_APPLE_DARWIN_RUSTFLAGS="--remap-path-prefix=$root=aiarc-app --remap-path-prefix=/Applications/Xcode.app=apple-sdk"
export CFLAGS_aarch64_apple_darwin="-ffile-prefix-map=$root=aiarc-app -ffile-prefix-map=/Applications/Xcode.app=apple-sdk"
export CXXFLAGS_aarch64_apple_darwin="$CFLAGS_aarch64_apple_darwin"
xcodebuild -project apps/macos/IntelligentArchive.xcodeproj -scheme 'Intelligent Archive' \
  -configuration Release -destination 'generic/platform=macOS' \
  -derivedDataPath "$out/DerivedData" -archivePath "$out/Local-Remapped-Rehearsal.xcarchive" \
  -disableAutomaticPackageResolution archive CODE_SIGN_STYLE=Manual CODE_SIGN_IDENTITY=- \
  CODE_SIGN_INJECT_BASE_ENTITLEMENTS=NO CLANG_MODULE_CACHE_PATH="$out/ModuleCache" \
  SWIFT_MODULE_CACHE_PATH="$out/ModuleCache" \
  "OTHER_SWIFT_FLAGS=\$(inherited) -file-prefix-map $root=aiarc-app -file-prefix-map /Applications/Xcode.app=apple-sdk"
app="$out/Local-Remapped-Rehearsal.xcarchive/Products/Applications/Intelligent Archive.app"
codesign --verify --deep --strict "$app"
for bundle in "$app" "$app"/Contents/PlugIns/*.appex; do
  name=$(/usr/libexec/PlistBuddy -c 'Print CFBundleExecutable' "$bundle/Contents/Info.plist")
  codesign --display --entitlements - --xml "$bundle"
  python3 -B script/check_release_paths.py "$bundle/Contents/MacOS/$name" \
    --forbid "$root" --forbid /Applications/Xcode.app
done
ditto -c -k --keepParent --sequesterRsrc "$app" "$out/Local-Rehearsal.zip"
```

## Checks before and after distribution signing

1. Approve the distribution identity and bundle identifiers. If the identifiers change, check the relationship between the app and both extension identifiers and review their references to the archive UTI `org.intelligentarchive.local.archive` together. Then rebuild the archive for signing. At this rehearsal stage, the local identifiers were provisional.
2. After obtaining the Developer ID Application certificate and corresponding private key, check that Xcode’s Developer ID export signs all three bundles with the same Team ID, each bundle’s entitlements, Hardened Runtime, and a timestamp. When signing manually, sign each `.appex` separately and sign the parent `.app` last. Use `--deep` for verification after signing. [Apple’s distribution signing guide](https://developer.apple.com/documentation/xcode/creating-distribution-signed-code-for-the-mac/)
3. After completing the remaining fixes, put the signed app and an Applications shortcut into a read-only DMG and sign the DMG with Developer ID Application. Once submission is approved, send the DMG with `notarytool` and save the notarization log. Staple and validate the ticket for an accepted DMG and record the final SHA-256. Install it from the DMG on another Mac or in an environment where the app has never been registered. Check the Finder compression action, list preview, text content, and thumbnail. [Apple’s packaging guide](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution) · [Apple’s notarization workflow](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow/)

## Unsigned macOS distribution candidate

Prebuilt distribution was scoped to macOS. A new local workspace held a fixed copy of `Intelligent Archive.app` 0.2.0 for Apple Silicon, including Quick Look preview and thumbnail extensions, and the `aiarc` CLI 0.1.0. The SHA-256 of each executable matched prior evidence. Ad hoc signatures passed verification and local path scans found zero matches. On APFS, the CLI was retested for zero bytes of plaintext remaining after interrupted decryption, byte-for-byte verification on retry, and preservation of existing or concurrently created output.

The app targets macOS 14.0 at minimum. The CLI Mach-O targets macOS 11.0 at minimum. At this stage, the candidate with provisional identifiers was tested on macOS 26.6.2 arm64. The next section records signing with the approved identifiers. [Distribution signing and notarization procedure (Japanese)](release-distribution-signing.md)

## Local candidates signed with Developer ID

On December 9, 2026 (JST), the app adopted the developer-selected identifier `dev.domizo.intelligentarchive` and child identifiers for the preview, thumbnail, UTType, CLI, and DMG. A Release archive was rebuilt with local paths remapped in Xcode 27.2. The app and extensions, a copy of the fixed CLI, and the DMG containing the CLI were signed with the existing Developer ID Application certificate and a secure timestamp. [Selected identifiers (Japanese)](adr/0037-macos-distribution-identifiers.md)

| Candidate before notarization | SHA-256 |
|---|---|
| `Intelligent-Archive-macos-arm64.zip` | `e680cd31d407e5cf16d82bad4f3f45a61f1b6e755472422e3f5cb183aeedfb7b` |
| `aiarc-macos-arm64.dmg` | `6ccf5589f43756177218d89b44a7ce66737dace43740d91e9251c17983a49718` |

- Five strict signature checks passed, including matching the embedded certificates and checking secure timestamps. Hardened Runtime and the expected entitlements were confirmed on four executables. After extracting the ZIP, the signatures of three bundles and all files were checked. The DMG was mounted read-only, and the CLI matched the signed copy and launched. The scan found zero local paths in the ten files in the extracted app or in the CLI.
- Logs confirmed that the signed app extracted from the ZIP opened an existing synthetic `.aiarc`. Because the older development app was the default UTType handler, its registration was temporarily removed for the test. The distribution build resolved as the default, the signed Quick Look extension displayed the preview in its own process, and six 256 × 256 thumbnails were verified. The original association was restored afterward.
- On interruption of a decryption process using the signed CLI, no named temporary plaintext remained and no final output appeared. Retrying reproduced the original, and both existing and competing output files were preserved. Formatting, Clippy, 63 workspace tests, the release build, and the standalone loopback TLS test passed.

The SHA-256 checks matched for all 21 items in the candidates and evidence. At this checkpoint, submission to Apple, ticket stapling, Gatekeeper verification of the distribution build, and publication were still pending.

## Install and update the distribution build

The GUI distribution format is a signed and notarized DMG. Open it, drag `Intelligent Archive.app` to **Applications**, and launch it once. To update, quit the previous version, replace the app in the same location, and launch the new copy. The updated app reloads the macOS Services list at startup. The distribution plan calls for a separate CLI DMG. [Finder instructions](phase5-finder-service.en.md) · [Apple’s Services registration guide](https://developer.apple.com/library/archive/documentation/Cocoa/Conceptual/SysServices/Articles/providing.html)

The GUI DMG root includes the project’s MIT `LICENSE`, `Third-Party Licenses`, the English `Getting Started.md`, and the Japanese `初回設定.md`. Both license sets remain available in the installed app under `Contents/Resources`. The exported Claude extension contains the project’s `LICENSE` and a `licenses/` directory for the bundled CLI’s dependencies. The separate CLI DMG procedure includes the project’s `LICENSE` and dependency notices for the full-featured CLI. [English setup guide](macos-local-ai-setup.en.md) · [Japanese setup guide](macos-local-ai-setup.md) · [Distribution signing procedure (Japanese)](release-distribution-signing.md#承認後のmacosアプリ手順)

Use the bundle identifier `dev.domizo.intelligentarchive` and the distribution naming convention for subsequent releases. Increment `CFBundleVersion` for each distribution build. Before publishing, verify a fresh install from a notarized DMG and an in-place update of an older version with the same identifier. Check startup with standard Gatekeeper settings, the Finder compression action, the `.aiarc` file association, and Quick Look. [Apple’s bundle version specification](https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundleversion) · [Apple’s distribution verification guide](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution)

On December 9, 2026, an older ad hoc–signed test build was replaced on macOS with an updated build using the same test bundle identifier and install location. Launching the new version made the Finder context-menu action appear without a separate reload of the Services list. Archive creation through Finder and a byte-for-byte comparison with the originals passed.

## Build 27 signed DMG and live verification

On December 9, 2026 (JST), Intelligent Archive 0.2.0 build 27 was created on macOS 26.6.2 arm64 with Xcode 27.2. The GUI DMG at this stage was 12,765,530 bytes. Its SHA-256 was `fd6ada8df7dce7ff374338041d67467c9a16d40fa115d135cabf874cadc78a8f`.

| Check | Result |
|---|---|
| Signatures and bundle contents | Developer ID Application signing and Apple secure timestamps were confirmed on the DMG, app, two Quick Look extensions, XPC service, and CLI. The five executables had Hardened Runtime enabled and zero build-path detections. DER entitlements for the app and extensions matched their configuration, with debugging permissions disabled. Read-only mounting, DMG checksum verification, and strict nested signature verification passed. |
| Distribution documents | MIT license text in the DMG and app matched the repository. Dependency notices and both setup guides were checked. The MIT text and dependency notices in the exportable Claude extension also matched. |
| Installation and launch | Build 26 in the user’s Applications folder was set aside and replaced with build 27 copied from the DMG. The registered app launched. Logs showed that it read two entries from the existing Basic 0.1 archive, and the fixture remained byte-for-byte identical. |
| Finder and Quick Look | The Services submenu displayed **Compress to .aiarc**. Quick Look showed `docs/a.txt` with the text `hello`. The OS used the installed extension. The fixture’s initial list display took 222.427 ms and producing a 256 × 256 thumbnail took 75.67 ms. |
| Bundled CLI and MCP | Full verification of existing Basic data passed. Two synthetic files were archived, extracted, and matched with the originals. Checks for 11 MCP tools and 27 rejected invalid requests passed. The Claude extension ran with writes and network access blocked, and `hello` and `docs/a.txt [0, 6)` matched the original. |

Rust formatting, Clippy, and the Release build passed. There were 85 passing default tests and 87 all-feature tests, with one existing exclusion in each configuration. Six signing configuration checks and four dependency license checks passed. All four cargo-deny categories passed, with ten existing duplicate dependency warnings.

This in-place update used the local DMG before notarization. The next section records notarization and Gatekeeper’s verdict for the downloaded artifact. Model inference and external AI client reconfiguration were outside the scope of this build 27 update test. The standalone CLI DMG was tracked separately. [Apple’s explanation of notarization and Gatekeeper](https://support.apple.com/en-us/102445) · [Notarization procedure (Japanese)](release-distribution-signing.md)

## Build 27 notarization and Gatekeeper verification

On December 10, 2026 (JST), a verified copy of build 27 was submitted to Apple for notarization. Apple returned `Accepted`, with zero issues in the notarization log. The submitted copy’s SHA-256 matched the original signed DMG. The final artifact is `Intelligent-Archive-0.2.0-27-macos-arm64.dmg`, with SHA-256 `8945237a125c82a6a83887a8d73d36e769e521f04aba8bad390764350ba65cb8` after stapling.

| Check | Result |
|---|---|
| Notarization ticket and signatures | The ticket was stapled to the DMG. `stapler validate`, strict DMG signature verification, and `hdiutil verify` passed. The original signed DMG was retained and its SHA-256 was checked again. |
| Gatekeeper | With Gatekeeper enabled on macOS 26.6.2, the final DMG, the copy fetched in Safari, and the installed app all returned `accepted` and `source=Notarized Developer ID`. Safari fetched the file from a loopback server. The SHA-256 and quarantine attribute were checked. LaunchServices opened the DMG, and copying the app preserved quarantine. |
| Installation and launch | The pre-notarization build 27 in the user’s Applications folder was set aside and replaced with the copy from the notarized DMG. The installed executable launched and logged that it opened two entries from a synthetic Basic archive. The fixture remained byte-for-byte identical. |

The test Mac had previously run development builds. Testing on an actual macOS 14 system, on a different Mac with a clean installation, and with the network disconnected during first installation was tracked separately, as was a standalone CLI DMG. This test preceded GitHub publication. [Apple’s Gatekeeper testing procedure](https://developer.apple.com/forums/thread/130560)

## DMG candidate with Local AI

On December 9, 2026, an `Intelligent Archive.dmg` candidate was created for version 0.2.0, build 4. It included the Developer ID Application–signed app, both Quick Look extensions, the Local AI XPC service and MCP-enabled CLI, an Applications shortcut, and `初回設定.md`. The DMG and five executables passed verification with zero build-path detections. Each Mac needs its runtime and model set up according to the guide. [Getting started](macos-local-ai-setup.en.md) · [ADR 0042 (Japanese)](adr/0042-distribution-local-ai.md)

The test Mac ran the app directly from the mounted read-only DMG. It opened an existing Basic 0.1 archive, recognized the default model, and accepted a model chosen through the file picker. A question in Japanese returned `hello` and `docs/a.txt [0, 6)` in the app. The bundled CLI confirmed all six bytes, including the final newline, and the archive SHA-256 matched the existing fixed fixture. At this checkpoint, re-signing with a timestamp, notarization, and Gatekeeper checks for the distribution build were still pending. [Live verification, signatures, and SHA-256 (Japanese)](../benchmarks/results/ai-direct-macos-dmg.json)

## The .aiarc document icon

The document icon matches the existing Quick Look thumbnail colors and shows a green archive box and “AIARC” on a page. The source was a generated PNG with transparency. The macOS `sips` and `iconutil` tools converted it to an ICNS with 16–1,024 px representations. The app’s document type and its exported UTType reference the same ICNS. [Source PNG](../apps/macos/Artwork/AIARC.png) · [macOS icon resource](../apps/macos/App/AIARC.icns) · [Apple’s document icon specification](https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundledocumenttypes/cfbundletypeiconfile)

The app’s `CFBundleIconFile` also references `AIARC.icns`. After updating to build 3 on macOS 26.6.2 arm64, the Intelligent Archive row in **Login Items & Extensions** showed the same artwork. [Apple’s app icon setting](https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundleiconfile)

On December 9, 2026, the Release archive was rebuilt on macOS 26.6.2 arm64 with a local ad hoc signature. The bundled ICNS matched the source byte for byte, and strict signature verification passed. With the test app set as the default `.aiarc` handler, AppKit rendered both the document icon and the UTType icon at 128 px. Both matched the bundled image with zero differences. The prior file association was restored.

Every file in the two Quick Look extensions matched their preceding ad hoc build. Quick Look thumbnail requests against this build ended in a timeout and a generation error. Later, Developer ID–signed build 27 passed OS-driven preview and thumbnail tests. [Build 27 verification](#build-27-signed-dmg-and-live-verification)

The generation prompt was as follows.

```text
Use case: logo-brand. Asset type: a single macOS Finder document icon for the Intelligent Archive .aiarc file format. Make a polished, simple upright white document with a folded upper-right corner. Center a bold archive-box symbol, an emerald lid on a deep teal container with one rectangular mint handle cutout. Place the small exact label “AIARC” in a deep teal footer stripe at the bottom of the page. Use deep teal #13383B and mint #ADDECA to match the existing visual identity, with a warm off-white page, a crisp outer edge and very subtle dimensional shading. Front-facing, balanced and centered on a square canvas. Keep about 10 percent transparent padding and a broad, recognizable silhouette that also reads at 16–32 pixels. Genuine transparent background, clean alpha outside the icon, no background decoration, no badges, no other text. Render the document icon as the whole subject.
```
