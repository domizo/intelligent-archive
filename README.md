<div align="center">

<img src="docs/assets/readme/app-icon.png" width="96" height="96" alt="">

# Intelligent Archive

*Preview and search your archives without extracting them.*

Pack many files into one lossless `.aiarc`. Connect Codex or Claude to search that archive and read what it needs.

<p>
  <a href="https://github.com/domizo/intelligent-archive/releases/tag/v0.2.0"><img src="docs/assets/readme/badge-release-en.png" height="26" alt="Release v0.2.0"></a>
  <a href="#codex-and-claude-access"><img src="docs/assets/readme/badge-ai.png" height="26" alt="Codex and Claude integration"></a>
  <a href="LICENSE"><img src="docs/assets/readme/badge-license-en.png" height="26" alt="MIT License"></a>
</p>

[![Download for macOS (Apple Silicon, macOS 14 or later)](docs/assets/readme/download-macos-en.svg)](https://github.com/domizo/intelligent-archive/releases/download/v0.2.0/Intelligent-Archive-0.2.0-27-macos-arm64.dmg)

[Download Windows x64 CLI (.zip)](https://github.com/domizo/intelligent-archive/releases/download/v0.2.2/aiarc-v0.2.2-windows-x86_64.zip) · [Download Linux x86_64 CLI (.tar.gz)](https://github.com/domizo/intelligent-archive/releases/download/v0.2.2/aiarc-v0.2.2-linux-x86_64.tar.gz) · [CLI setup and checksums](https://github.com/domizo/intelligent-archive/releases/tag/v0.2.2)

**English** · [Japanese](README.ja.md)

[Codex and Claude](#codex-and-claude-access) · [Quick start](#quick-start) · [macOS app](#macos-app-and-finder) · [Local AI and MCP](#local-ai-and-mcp) · [Supported platforms](#supported-platforms) · [Usage guide](docs/usage.en.md)

</div>

![A thin mint-green sheet sliding out of a layered dark-green archive case](docs/assets/readme/intelligent-archive-hero.webp)

> The notarized macOS release passed Gatekeeper and installation checks on Apple Silicon. [Release notes](https://github.com/domizo/intelligent-archive/releases/tag/v0.2.0) · [SHA-256 checksums](https://github.com/domizo/intelligent-archive/releases/download/v0.2.0/SHA256SUMS) · [DMG verification](docs/macos-app-distribution.en.md#build-27-notarization-and-gatekeeper-verification)

## What you can do

- **Read just the bytes you need.** Listings come from metadata. A byte-range read processes the compressed chunks that overlap the requested range. You can also extract individual files.
- **Find and preview files before extracting them.** Open an `.aiarc` in the macOS app and search by path, or press Space in Finder to browse it in Quick Look. Both display images, play and seek through videos, and show up to 64 KiB of supported plain text from existing Basic archives without writing the original files to disk. The app also lets you turn pages in supported PDFs.
- **Trace search results back to the source.** Search by filename or scan the contents of selected files. The CLI and MCP can return the original bytes, and the macOS app shows the paths and byte ranges used in a local AI answer.

## Codex and Claude access

After setup, attach a single Basic `.aiarc` in a local Codex Desktop chat or select it in the Intelligent Archive extension for Claude Desktop. You can ask the assistant to search the collection and cite the original file paths and byte ranges it used.

Use an existing Basic `.aiarc` as it is. The reader lists files from metadata and decompresses the chunks needed for a requested byte range. A scoped text search can scan selected files in an unindexed Basic archive. [How direct access works](spec/ai-access.en.md)

Select **Connect to AI…**, the link icon in the toolbar of the macOS build with local AI. It is available from the welcome screen. For a source build on Apple Silicon, install Xcode, Rust, and Python 3, then run `./script/build_and_run.sh --build-local-ai`. Copy the resulting `target/macos/local-ai/Intelligent Archive Local AI.app` to `~/Applications/Intelligent Archive.app` and open it. This gives Codex a standard location for the bundled `aiarc` helper. [Full setup guide](docs/desktop-ai-setup.md)

### Codex Desktop

1. Select **Connect to AI… → Codex Desktop → Install Attachment Skill**.
2. In a Codex Desktop chat running on **This computer**, drop in the `.aiarc` and ask Codex to search it. To select the skill explicitly, enter `$intelligent-archive`. [Attachment setup and verification](docs/desktop-ai-setup.md#read-an-attached-archive-in-codex-desktop)

![The Codex Desktop tab shows the installed and bundled skill versions in Connect to AI](docs/assets/readme/macos-connect-codex-en.webp)

For repeated access to one archive in a trusted local project, open it in Intelligent Archive. In the Codex tab, expand **Connect the Open Archive with MCP** and select **Copy Codex Setup**. [Codex MCP setup](docs/desktop-ai-setup.md#copy-a-setup-prompt-for-the-open-archive)

### Claude Desktop

1. Select **Connect to AI… → Claude Desktop → Open in Claude Desktop**. Approve **Install** in Claude.
2. In the extension's **Archive (.aiarc)** setting, select one archive and save. Check for **Intelligent Archive** under **+ → Connectors** in the chat, then ask Claude to search. The local MCP extension reads only the selected archive. [Extension setup and verification](docs/desktop-ai-setup.md#install-the-claude-desktop-extension)

![The Claude Desktop tab shows the extension version and Save Claude Extension in Connect to AI](docs/assets/readme/macos-connect-claude-en.webp)

Claude's regular chat also read one small Basic test file attached directly. This route uploads the whole archive to Claude, and `.aiarc` is absent from Claude's published list of supported attachment formats. Cloud models may also receive excerpts fetched by the desktop integrations. [Claude attachment test](docs/desktop-ai-setup.md#direct-attachment-in-claude-desktop) · [Claude's published attachment formats](https://support.claude.com/en/articles/8241126-upload-files-to-claude)

### Try a search and manage updates

Attach the [sample Basic archive](fixtures/basic-0.1.aiarc) in Codex, or select it in the Claude extension. Ask the assistant to find `hello` under `docs/` and cite the source including its final newline. The expected answer is `docs/a.txt`, with the match at `[0, 5)` and the original six bytes at `[0, 6)`. The byte ranges start at zero and exclude the end.

The integration panel compares **Installed** and **Bundled Version**. When it shows **Update Available**, choose **Update Attachment Skill** for Codex or **Update in Claude Desktop…** for Claude. After approving the update in Claude, select **Check Again** in Intelligent Archive to see the installed version. The update test preserved existing settings for both integrations. [Update instructions and results](docs/desktop-ai-setup.md#check-and-update-ai-integrations)

## Quick start

Use the prebuilt CLI to verify and open the sample archive without a Rust toolchain. [Linux x86_64](docs/usage.en.md#linux-x86_64) · [Windows x64](docs/usage.en.md#windows-x64)

### Build from source

Install Rust and a C compiler, then run these commands from the repository root on macOS or Linux. The sample Basic archive works without an AI model or a search index. [Build prerequisites and Windows executable](docs/usage.en.md#build-and-create-your-first-archive)

```sh
cargo build --release --locked -p aiarc-cli

./target/release/aiarc list fixtures/basic-0.1.aiarc
./target/release/aiarc read fixtures/basic-0.1.aiarc --path docs/a.txt --offset 0 --length 6
./target/release/aiarc verify fixtures/basic-0.1.aiarc --full
```

The listing includes `docs/a.txt`. The `read` command writes six bytes to standard output, including the newline after `hello`. [Create, read, and extract your own archives](docs/usage.en.md#build-and-create-your-first-archive)

## macOS app and Finder

On Apple Silicon, install Xcode and Rust, then run `./script/build_and_run.sh` to build and launch the app. Register the app and its bundled extensions with macOS to use Quick Look and the Finder compression action. [Build and registration](docs/phase2.en.md) · [Search and preview in the app](docs/phase2.en.md#search-and-preview-in-the-app) · [Supported preview formats](docs/quick-look-media.en.md) · [Finder compression action](docs/phase5-finder-service.en.md)

In build 25 or later, the default language is **English**. Press **Command–Comma (⌘,)** to open **Settings**, then use **Language** to switch between English and Japanese. Your choice is saved for future launches.

![Preview Only shows Pavilion at Dawn from a Basic archive in the English macOS app](docs/assets/readme/macos-image-preview-en.webp)

Select an archive in Finder and press **Space** to open Quick Look. Select an image from the list to preview it.

![Finder Quick Look lists the files in Still Forms and previews Coastal Gallery in English](docs/assets/readme/macos-quick-look-en.webp)

## Local AI and MCP

In the macOS build with local AI enabled, open a Basic archive and select **Local AI**. The model runs on your Mac and the answer shows the original file paths and byte ranges it used. [Install the app and set up local AI](docs/macos-local-ai-setup.en.md)

![Local AI answers a question about Still Forms and cites Notes/Exhibition.txt with original byte ranges](docs/assets/readme/macos-local-ai-en.webp)

Other MCP clients can run the read-only server with an explicit list of allowed archives. [Manual MCP setup](docs/desktop-ai-setup.md#build-the-mcp-command-for-manual-setup) · [CLI search and indexing](docs/usage.en.md#ai-context-full-text-search-and-mcp)

## Supported platforms

| Interface | What it supports |
| --- | --- |
| CLI | Create, list, read byte ranges, extract, and verify on macOS, Linux, and Windows. [Usage guide](docs/usage.en.md#build-and-create-your-first-archive) |
| macOS app | Create and extract archives, search by path, and preview images, videos, text, and PDFs on Apple Silicon. Includes Finder integration and optional local AI search. [macOS guide](docs/phase2.en.md) · [Local AI guide](docs/macos-local-ai.en.md) |
| Windows viewer | Browse archives in read-only mode and view stored previews on Windows x64. [Build and verification](docs/phase4-windows-viewer.en.md) |
| Python SDK and Rust | Read and search archives from applications and scripts. [Python SDK](docs/usage.en.md#python-sdk) · [Rust Core architecture](docs/architecture.en.md) |
| Web Reader | Experimental WebAssembly reader for listing, byte-range reads, and integrity checks in a browser. [Run and verify](docs/phase4-web-reader.en.md) |

## Format and verification

Basic stores regular files and directories. Preview adds image and text previews, and Intelligence can store derived search data. Dedicated CLI commands handle snapshots and encryption. The archive stores original file bytes and relative paths. The usage guide describes support for ACLs, extended attributes, and other metadata. [Format specification](spec/format-0.1.en.md) · [Stored data and limitations](docs/usage.en.md#stored-data-and-limitations)

On a roughly 1 GiB non-repeating synthetic dataset, listing files read **0 B of original file data**. On Apple M3 Max with APFS, a warm **64 KiB source read took 0.469 ms at p95** across 25 MCP calls. The initial read fetched 155,338 B across two chunks. [Benchmark setup and results](docs/ai-direct-access.en.md#performance)

[Usage guide](docs/usage.en.md) · [Security and verification](docs/security.en.md) · [macOS build 27 source provenance](docs/source-provenance.en.md) · [Development specification](DEVELOPMENT_SPEC.en.md) · [Design decisions](docs/adr/README.en.md)

## License

Intelligent Archive's own code is available under the MIT License. The macOS, Linux, and Windows distributions include the applicable third-party license notices. [MIT License](LICENSE)
