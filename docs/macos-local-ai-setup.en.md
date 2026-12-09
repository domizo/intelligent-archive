# Getting Started with Intelligent Archive

## Install and open an archive

This app runs on Apple Silicon Macs with macOS 14 or later. You can create, preview, and extract archives without setting up AI.

1. Open the DMG and drag **Intelligent Archive** to **Applications**. When the copy finishes, open the app from Applications.
2. The app uses English on first launch. To switch to Japanese, press **⌘,** to open **Settings…** and choose the Japanese option in **Language**. To switch back, press **⌘,** and select **English** in the language picker.
3. Press **⌘O** or choose **Open Archive…** to open an existing `.aiarc`. Select an item in the list to preview it. To try it with your own file, choose **New Archive…** and select the **Basic** profile. To preview an archive in Finder, select the `.aiarc` and press Space.

Open **LICENSE** on the DMG for the app’s MIT license and **Third-Party Licenses** for the dependency notices. After installation, choose **Show Package Contents** in Finder and open `Contents/Resources` to find both.

## Optional desktop AI integrations

Select **Connect to AI…**, the link icon in the toolbar, even before opening an archive. These integrations work without downloading a local model. A desktop client may send retrieved content to its cloud model. To keep your questions and archive contents on your Mac, use the app’s **Local AI**.

### Codex Desktop

1. Select **Connect to AI… → Codex Desktop → Install Attachment Skill**. If Codex does not show the skill, quit and reopen Codex. [Codex skills](https://learn.chatgpt.com/docs/build-skills)
2. Start a local Codex chat (**This computer**) and attach an existing Basic `.aiarc`. You can select the skill explicitly with `$intelligent-archive`. Ask a question such as “Find this term in the `.txt` files and cite the original path and byte range.” [Codex environments](https://learn.chatgpt.com/docs/environments/modes)

### Claude Desktop

1. Select **Connect to AI… → Claude Desktop → Open in Claude Desktop** and approve **Install** in Claude. You can also use **Save Claude Extension…** to save the `.mcpb` and install it from Claude Desktop’s extension settings. [Claude Desktop extension installation](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)
2. In the extension’s **Archive (.aiarc)** setting, select one Basic archive for read-only access, then click **Save**. Open **+ → Connectors** in the chat, check that **Intelligent Archive** appears, and ask for the original path and byte range. To read another archive, change the selected file in the extension settings.

### Update an integration

After updating the app, open **Connect to AI…** and compare **Installed** and **Bundled Version**. When you see **Update Available**, choose **Update Attachment Skill** or **Update in Claude Desktop…**. For Claude, approve the update in Claude Desktop, then return to Intelligent Archive and select **Check Again**.

## Optional Local AI setup

The app’s **Local AI** reads the parts of the open Basic archive it needs and answers questions on your Mac. Setup requires a model and local runtime. An OpenAI API key is unnecessary.

### Install the runtime and download the model

1. Place the macOS `ChatGPT.app` with its bundled Codex CLI in `/Applications` or `~/Applications`. If you use a standalone Codex CLI, the app looks for it in `/opt/homebrew/bin/codex` or `/usr/local/bin/codex`. [OpenAI downloads](https://chatgpt.com/download/)
2. Install Python 3.10 or later and `llama-server`. Homebrew officially supports macOS 15 and later. Intelligent Archive looks for these tools in `/opt/homebrew/bin` or `/usr/local/bin`. [Homebrew system requirements](https://docs.brew.sh/Installation) · [llama.cpp formula](https://formulae.brew.sh/formula/llama.cpp)

   ```sh
   brew install python3 llama.cpp
   /opt/homebrew/bin/python3 --version
   /opt/homebrew/bin/llama-server --version
   ```

3. In LM Studio’s **Discover** tab, search for `lmstudio-community/gpt-oss-20b-GGUF` and download `gpt-oss-20b-MXFP4.gguf` (about 12.1 GB). If you already have that GGUF file, you can reuse it. Intelligent Archive starts the model when you ask a question. [LM Studio model downloads](https://lmstudio.ai/docs/app/basics/download-model) · [GGUF model file](https://huggingface.co/lmstudio-community/gpt-oss-20b-GGUF/blob/main/gpt-oss-20b-MXFP4.gguf)

### Ask a question and check the source

1. Open a Basic archive and select **Local AI** in the toolbar. If you saved the GGUF outside LM Studio’s default folder, select **Choose Model…** and locate the file. **Restore Default** switches back to the default location.
2. Specify what to look for and include a folder name or file extension, then select **Ask**. The answer shows the original paths and byte ranges it used. Byte ranges start at zero and exclude the end. For example, `[0, 6)` covers the first six bytes.
3. Allow time for the model to load on the first question. To cancel, select **Stop** or close the question panel.

If the app reports a missing runtime or model, run the version commands above, check the location of `ChatGPT.app`, and confirm that the model download finished. Then select **Recheck Settings**. The app’s default model path is shown below.

```text
~/.lmstudio/models/lmstudio-community/gpt-oss-20b-GGUF/gpt-oss-20b-MXFP4.gguf
```
