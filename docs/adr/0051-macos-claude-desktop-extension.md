# ADR 0051 macOSアプリからClaude Desktopへの拡張

macOSアプリの **AIと連携…** にClaude Desktopタブを追加する。拡張はApple Silicon向けの既存MCP対応CLIを含む `.mcpb` としてビルド時に同梱する。ユーザーは拡張をClaude Desktopで直接開くか、保存してClaude Desktopの設定から選ぶ。インストールの承認と対象ファイルの選択はClaude Desktopで行う。[操作手順](../desktop-ai-setup.ja.md#claude-desktopに拡張をインストールする)・[MCPBマニフェスト](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)

マニフェストのファイル選択は1件を必須にする。パッケージはマニフェストと署名済みのCLIで構成し、対象パスはClaude Desktopで選ぶ。選択したパスは既存の `aiarc mcp serve` の `--allow-archive` へ独立した引数で渡し、そのファイルだけを読み取り専用で開く。MCPの検索と原本範囲の照合には既存のReaderを使う。[直接アクセスの仕様](../../spec/ai-access.md)

Claude Desktop側で拡張と対象ファイルを管理する。Claude Desktopで取得した検索結果や原本範囲はクラウドモデルに届く可能性がある。質問と内容をMac内だけで扱う場合は既存のローカルAIを使う。[Claude Desktopの拡張設定](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)・[ADR 0041](0041-macos-local-ai.md)
