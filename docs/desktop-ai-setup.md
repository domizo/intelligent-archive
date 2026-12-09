# Connect Intelligent Archive to a desktop AI app

English · [Japanese](desktop-ai-setup.ja.md)

Codex Desktop and Claude Desktop can use the read-only Intelligent Archive MCP server to list files, search UTF-8 text, and cite original paths and byte ranges. An existing Basic 0.1 `.aiarc` works without extraction, conversion, or an index. With a fresh Basic archive, use a scoped literal search for text or a metadata search for filenames. [Search modes and limits](../spec/ai-access.md#%E6%B1%BA%E5%AE%9A%E7%9A%84%E3%81%AA%E6%A4%9C%E7%B4%A2%E3%81%A8%E7%B4%A2%E5%BC%95)

## Check and update AI integrations

In the macOS build with local AI, select **Connect to AI…**, the link icon in the toolbar. It is available from the welcome screen. The instructions use the English interface introduced in build 25. Press **Command–Comma (⌘,)** to open **Settings**. To switch back to English, select **English** in the language picker. The Codex Desktop and Claude Desktop tabs show the installed and bundled versions and indicate when an update is available.

- **Codex Desktop.** When **Update Available** appears, select **Update Attachment Skill**. Intelligent Archive updates `SKILL.md` when its content matches a version the app shipped. It preserves custom edits and symbolic links, along with Codex settings, MCP registrations, and other files in the skill folder. Restart Codex if the change does not appear. [Codex skill discovery](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)
- **Claude Desktop.** When an update is available, select **Update in Claude Desktop…** and approve the update in Claude. The bundle retains the extension identifier and the **Archive (.aiarc)** setting. Return to the panel and select **Check Again** to see the installed version. [Claude extensions and updates](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)

On December 9, 2026, both integrations updated from `0.1.0` to `0.1.1` on this Mac. The app showed the new installed versions. The installed skill and Claude extension executable matched their bundled copies, and the Codex Desktop app-server detected one enabled Intelligent Archive skill. Codex settings and Claude's extension and MCP settings kept the same SHA-256 hashes, and Claude's configuration still showed the previously selected archive. [Verification details in Japanese](desktop-ai-setup.ja.md#%E6%9B%B4%E6%96%B0%E3%81%AE%E6%A4%9C%E8%A8%BC)

## Read an attached archive in Codex Desktop

In the macOS build with local AI, select **Connect to AI… → Codex Desktop → Install Attachment Skill**. Intelligent Archive installs the bundled skill for the current user at `~/.agents/skills/intelligent-archive/SKILL.md`. One installation covers future archives. Start a new local Codex chat, and restart Codex if it does not detect the skill. [Skill file](../integrations/skills/intelligent-archive/SKILL.md) · [Codex skill locations and discovery](https://learn.chatgpt.com/docs/build-skills)

### Manual installation

If your build lacks the bundled installer, link the skill into your Codex user skills directory from the repository root. Use this command on the first installation.

```sh
mkdir -p "$HOME/.agents/skills"
ln -s "$PWD/integrations/skills/intelligent-archive" "$HOME/.agents/skills/"
```

### Use an attachment

The skill can use the signed `aiarc` helper bundled with the local AI build of Intelligent Archive in `~/Applications` or `/Applications`, or a trusted local `aiarc` you installed separately. [Build the CLI](usage.md#%E3%83%93%E3%83%AB%E3%83%89%E3%81%A8%E6%9C%80%E5%88%9D%E3%81%AE%E3%82%A2%E3%83%BC%E3%82%AB%E3%82%A4%E3%83%96)

1. In Codex Desktop, select **Work in → This computer**, then attach or drop your `.aiarc` file into the composer. When the archive is already in the local project, you can select it with `@`. [Codex file attachments](https://learn.chatgpt.com/docs/changelog#codex-app-26-205) · [Local chats](https://learn.chatgpt.com/docs/environments/modes)
2. Ask what the archive contains or request a specific search. You can type `$intelligent-archive` to select the skill explicitly. Try the repository fixture `fixtures/basic-0.1.aiarc` and ask Codex to find `hello` under `docs/`, read its source including the newline, and show the path and byte range. The expected source is `docs/a.txt` at `[0, 6)`.

Codex runs the CLI against the selected local file. The CLI lists metadata and reads the relevant parts of the archive without extracting files. You can select another attachment for a later question. Retrieved excerpts may enter the model context when the chat uses a cloud model.

See [Direct attachment in Claude Desktop](#direct-attachment-in-claude-desktop) for the result in a regular Claude chat. The `@` picker in a local Claude Code Desktop session can reference a local file for use with `aiarc`. Direct `.aiarc` attachment in the Code tab is unverified. The published upload-format list for regular ChatGPT chats omits `.aiarc`. [Claude Code Desktop file references](https://code.claude.com/docs/en/desktop#add-files-and-context-to-prompts) · [ChatGPT uploads](https://help.openai.com/en/articles/8555545-uploading-files-and-audio-to-chatgpt)

### Verification

On December 9, 2026, the Basic fixture `fixtures/basic-0.1.aiarc` was attached directly to a Codex Desktop chat. Codex passed the local path from the attachment to the bundled CLI with disk writes and network access blocked. The response cited `docs/a.txt`, the match `hello` at `[0, 5)`, and the original six bytes including the newline at `[0, 6)`. The source bytes were checked in memory, and the archive SHA-256 matched before and after. [Test environment and SHA-256 in Japanese](desktop-ai-setup.ja.md#%E6%B7%BB%E4%BB%98%E3%82%92%E8%B5%B7%E7%82%B9%E3%81%A8%E3%81%97%E3%81%9F%E8%AA%AD%E3%81%BF%E5%8F%96%E3%82%8A%E3%81%AE%E6%A4%9C%E8%A8%BC)

## Copy a setup prompt for the open archive

1. Open a Basic 0.1 `.aiarc` in Intelligent Archive on macOS. The same entry point accepts 0.1 Preview and Intelligence archives.
2. Select **Connect to AI… → Codex Desktop**. Expand **Connect the Open Archive with MCP**, check the archive path, and select **Copy Codex Setup**.
3. In Codex Desktop, open a **trusted local project** and paste the prompt into a chat. It asks Codex to add the server to that project's configuration and limits the server to the one archive you opened. Once the entry is saved, open a new local chat in the same project and use `/mcp` to check the connection.
4. Ask Codex to search the archive and cite the internal path and original byte range. For example, with the repository fixture `fixtures/basic-0.1.aiarc`, ask it to search for `hello` under `docs/` and read the entire match's source file. The expected result is `docs/a.txt` at `[0, 6)`, including the newline.

The app copies setup text to the clipboard on your Mac. The prompt includes the archive's absolute path and, when available, points to the MCP-enabled CLI bundled with the app. If the build has no bundled CLI, use a trusted `aiarc` with the `mcp` feature. Review the prompt before pasting it. Pasting it into a cloud-backed chat can share that path, and subsequent tool calls can return archive content to the model. To keep questions and content on your Mac, use the app's **Local AI**. [Codex project configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=app#connect-codex-to-an-mcp-server) · [Local AI setup (Japanese)](macos-local-ai-setup.md)

## Copy the Codex setup prompt

Open the Intelligent Archive repository as a **local Codex project**. Copy this text into a Codex chat to set up and test the connection with the repository's synthetic archive.

```text
Read docs/desktop-ai-setup.md and set up the read-only Intelligent Archive MCP
server for this trusted local project. Use the project-scoped Codex configuration
and preserve the other settings. Register only fixtures/basic-0.1.aiarc under the
name intelligent-archive-demo, using absolute paths for the CLI and the archive.
If a restart is needed, tell me how to resume the check. Use MCP to search for
hello with literal mode, allow_scan enabled, and the docs/ path prefix. Read
the entire six-byte original in docs/a.txt, including the newline.
Show the internal path and the byte range. Ask before granting access to any
other archive.
```

The expected path is `docs/a.txt`. Searching for `hello` matches `[0, 5)`, and reading the entire file returns `hello\n` at `[0, 6)`. The upper endpoint is excluded. The direct-access tests exercised Codex app-server and `codex exec` against this fixture. [Verification](ai-direct-access.md)

## Build the MCP command for manual setup

With Rust and a C compiler installed, run this from the repository root. The shell example uses macOS paths.

```sh
cargo build --release --locked --target-dir target/intelligence -p aiarc-cli --features mcp
printf '%s\n' "$PWD/target/intelligence/release/aiarc" "$PWD/fixtures/basic-0.1.aiarc"
```

Use the two absolute paths printed above for the executable and the archive in the following examples. Windows uses `aiarc.exe`. [Build requirements](usage.md#%E3%83%93%E3%83%AB%E3%83%89%E3%81%A8%E6%9C%80%E5%88%9D%E3%81%AE%E3%82%A2%E3%83%BC%E3%82%AB%E3%82%A4%E3%83%96)

## Codex Desktop

1. In the ChatGPT desktop app, select **Codex** and open a local chat. Go to **Settings → MCP servers → Add server** and select **STDIO**.
2. Name the server `intelligent-archive-demo`. Set the command to the absolute path to `aiarc`. Enter four separate arguments in this order. Use `mcp`, `serve`, `--allow-archive`, and the absolute path to the sample archive.
3. Save and restart as prompted. Use `/mcp` in the chat to check the connection, then ask Codex to read `docs/a.txt` and cite its original path and byte range.

The Settings entry uses the shared Codex configuration. To configure access for one trusted project, merge the following into its `.codex/config.toml` with your own absolute paths. Remove that entry or disable the registered server when you finish. [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=app#configure-in-the-chatgpt-desktop-app)

```toml
[mcp_servers.intelligent-archive-demo]
command = "/path/to/intelligent_archive/target/intelligence/release/aiarc"
args = ["mcp", "serve", "--allow-archive", "/path/to/intelligent_archive/fixtures/basic-0.1.aiarc"]
```

## Install the Claude Desktop extension

1. In Intelligent Archive on an Apple Silicon Mac, select **Connect to AI… → Claude Desktop → Open in Claude Desktop**. You can do this from the welcome screen or with an archive open. Builds with the bundled MCP CLI include the extension. To build it from source, use `./script/build_and_run.sh --build-local-ai`.
2. Review the extension in Claude Desktop and approve installation. To install through settings, select **Save Claude Extension…** in Intelligent Archive, then go to **Settings → Desktop app → Manage** next to Extensions, followed by **Advanced settings → Install Extension…** in Claude Desktop. On older layouts, start at **Settings → Extensions**. Select the saved `.mcpb`. [Official Claude Desktop instructions](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)
3. Under **Archive (.aiarc)** in the extension's settings, select the `.aiarc` file you want to use and click **Save** to store the setting in Claude Desktop. If **Enable this connector** appears, turn it on. If the archive is open in Intelligent Archive, use **Copy Archive Path** and paste it in the macOS file picker with **⌘⇧G**. If the confirmation dialog does not appear, bring Claude Desktop to the foreground and click **Save**. The local MCP server opens the selected file with read-only access. To switch archives, change the file in the extension's configuration.
4. In Claude Desktop's chat input, open **+ → Connectors** and check for Intelligent Archive. Ask it to search the archive. For example, with `fixtures/basic-0.1.aiarc`, ask it to search for `hello` under `docs/`, read the entire source file including the final newline, and show the internal path and original byte range with an exclusive end. The expected answer is `docs/a.txt` at `[0, 6)`.

Disable Intelligent Archive in Claude Desktop's extension settings when you finish. Organization policies can limit custom extensions. Claude Desktop runs the MCP server locally and can send the text it retrieves to Claude's cloud model. To keep questions and content on the Mac, use Intelligent Archive's **Local AI**. [Claude Desktop extensions](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop) · [Local AI setup (Japanese)](macos-local-ai-setup.md)

On Apple Silicon, Claude Desktop 18.19841.1 used the installed extension to search the existing Basic fixture and cite `docs/a.txt` at `[0, 6)`, including the newline. [Verification results (Japanese)](desktop-ai-setup.ja.md#claude%E7%94%A8%E6%8B%A1%E5%BC%B5%E3%81%AE%E6%A4%9C%E8%A8%BC%E8%A8%98%E9%8C%B2)

### Direct attachment in Claude Desktop

On December 9, 2026, a regular chat in Claude Desktop 18.35363.2 on macOS accepted the existing 417-byte synthetic Basic fixture `fixtures/basic-0.1.aiarc` through **+ → Add files → Upload from computer**. Claude Opus 5.5 ran Python against the uploaded file in memory and checked the recorded BLAKE3 hashes for the original bytes, manifest, and index. The chat displayed `docs/a.txt`, the `hello` match at `[0, 5)`, and the original six bytes including the newline at `[0, 6)`. The bundled local CLI confirmed the same result. The chat showed no extracted output and no Intelligent Archive MCP tool calls. [Verification details in Japanese](desktop-ai-setup.ja.md#claude-desktop%E3%81%A7%E3%81%AE%E7%9B%B4%E6%8E%A5%E6%B7%BB%E4%BB%98)

Direct attachment uploads the entire file to Claude. This test covered a single small Basic archive with stored, uncompressed data. The published Claude upload-format list omits `.aiarc`. [Claude file uploads](https://support.claude.com/en/articles/8241126-upload-files-to-claude) · [Claude code execution](https://support.claude.com/en/articles/12111783-create-and-edit-files-with-claude)

### Manual Claude Desktop configuration

Open **Settings → Developer → Edit Config** and add the entry inside `mcpServers`, keeping your other entries. Replace the example paths with the printed absolute paths. Quit and reopen Claude Desktop, then check **+ → Connectors** for the server.

```json
{
  "mcpServers": {
    "intelligent-archive-demo": {
      "command": "/path/to/intelligent_archive/target/intelligence/release/aiarc",
      "args": [
        "mcp",
        "serve",
        "--allow-archive",
        "/path/to/intelligent_archive/fixtures/basic-0.1.aiarc"
      ]
    }
  }
}
```

[Local server configuration](https://modelcontextprotocol.io/docs/develop/connect-local-servers)

## ChatGPT chat and data handling

For local STDIO access in the ChatGPT desktop app, select **Codex**. Ordinary ChatGPT custom MCP connections use a remote endpoint or Secure MCP Tunnel. To attach a single document to a regular chat, use a supported format such as PDF or plain text. [Custom MCP connections](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt) · [Supported attachments](https://help.openai.com/en/articles/8555545-uploading-files-and-audio-to-chatgpt)

ChatGPT Work desktop plugins can bundle a local MCP server. An Intelligent Archive plugin for Work remains an integration option. [Desktop-only plugins](https://developers.openai.com/plugins/deploy/desktop-only) · [Testing with a local plugin list](https://developers.openai.com/plugins/build/plugins#build-your-own-curated-plugin-list)

The server grants read-only access to the contents of each archive listed by `--allow-archive`. To use your own Basic archive, update that path and restart the client. The client can send retrieved text to its cloud model even when the server runs on your computer. Use the macOS app's **Local AI** with a local model when the question and archive contents need to stay on the Mac. [Local AI setup (Japanese)](macos-local-ai-setup.md)

PDF page preview runs inside the macOS app. The current MCP tools provide original byte ranges and UTF-8 text access. PDF text extraction and OCR are outside their supported formats. [Direct access tools](../spec/ai-access.md#api%E3%81%A8%E3%83%84%E3%83%BC%E3%83%AB) · [PDF preview (Japanese)](phase2.md#pdf%E3%81%AE%E3%83%9A%E3%83%BC%E3%82%B8%E8%A1%A8%E7%A4%BA)
