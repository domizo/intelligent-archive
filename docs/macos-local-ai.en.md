# Ask about a Basic archive in the macOS app

English · [日本語](macos-local-ai.md)

The DMG setup guide covers the runtime and model selection. [Getting started](macos-local-ai-setup.en.md)

From the repository root on an Apple Silicon Mac, build and launch the app with Local AI.

```sh
./script/build_and_run.sh --local-ai fixtures/basic-0.1.aiarc
```

The command builds the app in `target/macos/local-ai`. If you omit the archive argument, press **⌘O** after launch and open an existing Basic archive. Select **Local AI** in the archive window, enter a question, and select **Ask**. The answer shows the original paths and byte ranges it used. `[0, 6)` covers the first six bytes and excludes offset 6.

To find a file, give its name or extension. To search for a phrase within files, include a folder or extension in the question. Select **Stop** to cancel a running request. Closing the question sheet or opening a different archive also closes the request connection.

Local AI uses the Codex CLI bundled with an installed `ChatGPT.app`, Python 3.10 or later and `llama-server` (available through Homebrew), and `gpt-oss-20b-MXFP4.gguf` in LM Studio’s default directory. You can get the model without downloading it from the command line. Use `--build-local-ai` to build without launching. [CLI prerequisites and startup (Japanese)](codex-local-usage.md)

## App and source data handling

The GUI runs in the existing macOS App Sandbox. The bundled XPC service verifies that the connection comes from this build of the app and provides the single open Basic archive to the read-only MCP server. Communication between Codex and the inference server stays on the Mac’s loopback interface. Original paths and byte ranges come from successful MCP reads. The model’s answer appears in a separate field. [Apple’s Process documentation](https://developer.apple.com/documentation/foundation/process?changes=_8) · [Design decision (Japanese)](adr/0041-macos-local-ai.md)

## Verification on macOS

On December 9, 2026, the local build opened the existing `basic-0.1.aiarc` on macOS 26.6.2. In the **Local AI** sheet, a Japanese question requested a filename search for `.txt` and source verification. The answer showed `hello`. The source field showed `docs/a.txt` and `[0, 6)`. The CLI read the same range as `hello\n`, and the archive SHA-256 matched the fixed fixture value.

Local verification passed for the ad hoc signatures of the app and its bundled XPC service. App Sandbox was confirmed for both the standard and Local AI builds. Nine Python relay and citation extraction tests, six Swift runner tests, and the existing Finder, Quick Look, and app model checks passed. [Machine-readable results](../benchmarks/results/ai-direct-macos-app.json)
