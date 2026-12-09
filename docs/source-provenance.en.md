# Source provenance for macOS build 27

This source tree corresponds to the notarized Apple Silicon GUI release of Intelligent Archive 0.2.0, build 27. It builds the app, two Quick Look extensions, the local AI XPC service, and the MCP-enabled CLI. It contains fixed test fixtures and regression tests. [Distribution and verification](macos-app-distribution.en.md) · [Build settings](../script/build_macos_candidate.sh) · [Japanese](source-provenance.md)

| Item | Recorded value |
| --- | --- |
| macOS and Xcode | macOS 26.6.2 arm64, Xcode 27.2 (27B52) |
| Rust | rustc 1.100.1 |
| `Cargo.lock` SHA-256 at the release source | `6ec8d2f70a99f788bf0cad72c7319b8af208f07ef3ce1907d7fc69027105f29f` |
| Stapled GUI DMG SHA-256 | `8945237a125c82a6a83887a8d73d36e769e521f04aba8bad390764350ba65cb8` |

The `v0.2.0` tag identifies the release source. For the commit and Git tree corresponding to the republished DMG, see the public release notes. [Release and source record](https://github.com/domizo/intelligent-archive/releases/tag/v0.2.0)

## Compare executable code

The macOS Rust Core uses the default `aiarc-ffi` configuration. The bundled `aiarc-cli` enables `mcp`. A local rebuild compares the executable code because distribution adds signatures and notarization tickets later. Compiler-visible source paths and the toolchain can also affect a rebuild. [Core build settings](../script/build_macos_core.sh) · [CLI build settings](../script/build_release_cli.py) · [Build 27 signing and notarization](macos-app-distribution.en.md#build-27-notarization-and-gatekeeper-verification)

A rebuild from the public source was compared with the `__TEXT,__text` sections of the app, both Quick Look extensions, XPC service, and CLI in build 27. The app and Quick Look preview extension each had one generated Swift instruction that depended on the source path length. Both matched after rebuilding with the same compiler-visible path length.

The source includes the setup guides, product license, and dependency notice generator used for the notarized DMG. The repository contains summaries and shareable measurements. Machine-specific evidence is kept separately. [English setup guide](macos-local-ai-setup.en.md) · [Japanese setup guide](macos-local-ai-setup.md) · [MIT License](../LICENSE)

## Repeat the native Windows checks

For tests that check the designated native machine, set the local `AIARC_WINDOWS_TEST_ADDRESS` variable to that machine's IPv4 address. Start the test's `START-*.cmd` launcher from the PowerShell session that has the variable. Use the same value during result verification. Keep the address out of the repository and use the locally retained originals when checking historical evidence.
