# ADR 0050 macOSアプリからCodex Desktopへの設定

macOSアプリで開いているアーカイブをCodex Desktopで検索できるように、ツールバーからアーカイブ固有の設定プロンプトをコピーする。対象はMCPに対応する0.1形式とする。アプリは現在の対象を表示し、ユーザーが明示的にホスト内のクリップボードにコピーする。Codexプロジェクトの設定とチャットへの貼り付けはアプリの外で行う。[操作手順](../desktop-ai-setup.ja.md#開いているアーカイブの設定をコピー)

接続には既存の `aiarc mcp serve` を再利用する。STDIOの起動引数はJSONの配列にし、`--allow-archive` と絶対パスを別々に指定して1件だけ読み取り専用で開く。MCP側はパス内のシンボリックリンクを拒否するため、コピーするパスはアプリで解決する。制御文字や改行、表示順を変える方向制御文字を含むパスは拒否する。アプリにMCP対応CLIが同梱されているときはそのCLIを使い、同梱されていないビルドでは信頼できるMCP対応CLIを使う。プロンプトは信頼済みのローカルプロジェクト単位のCodex設定に登録するよう求める。別のアーカイブを指す登録は、ユーザーに確認してから扱う。[直接アクセスの仕様](../../spec/ai-access.md)・[CodexのMCP設定](https://learn.chatgpt.com/docs/extend/mcp?surface=app#connect-codex-to-an-mcp-server)

プロンプトには絶対パスが含まれる。Codexでクラウドモデルを使う場合、チャットに貼り付けたパスやMCPが取得した内容がモデルに送られることがある。Mac内に限定した検索には既存のローカルAIを使う。[ローカルAI](../macos-local-ai-setup.md)・[ADR 0041](0041-macos-local-ai.md)
