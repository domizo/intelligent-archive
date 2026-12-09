# ADR 0052 Codexのチャットから添付アーカイブを読む

Codex Desktopのローカルチャットで選択された `.aiarc` の参照先を、その質問の読み取り対象にする。Intelligent Archiveスキルが既存CLIの概要、一覧、検索、範囲読み取りを使い、ファイルを展開せずに原本の内部パスとバイト範囲を確認する。アプリ同梱のCLIを利用できるため、初回のスキル追加後はアーカイブごとの準備を省ける。[操作手順](../desktop-ai-setup.ja.md#codex-desktopで添付したアーカイブを読む)・[Codex Desktopのファイル添付](https://learn.chatgpt.com/docs/changelog#codex-2026-02-05-app)

外部ツールから任意のホストパスを受け取る操作はMCPに追加しない。スキルはクライアントがそのチャットに渡したローカルパスだけをCLIに指定する。内部パスと原本の内容はデータとして扱い、検索対象を絞って必要な原本範囲を読む。ローカルでファイルを読む権限はクライアントの実行環境に従う。[直接アクセス仕様](../../spec/ai-access.md)

ローカル読取後にクラウドモデルへ渡る内容は、使用するクライアントとモデルの設定に従う。通常のChatGPTおよびClaudeの添付形式一覧に `.aiarc` は掲載されていない。Claude Code Desktopのローカルファイル参照と、Claudeの通常チャットの添付は別の機能である。[ChatGPTの対応形式](https://help.openai.com/en/articles/8555545-uploading-files-and-audio-to-chatgpt)・[Claudeの対応形式](https://support.claude.com/en/articles/8241126-upload-files-to-claude)・[Claude Code Desktopのファイル参照](https://code.claude.com/docs/en/desktop#add-files-and-context-to-prompts)
