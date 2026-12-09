# ADR 0054 macOSアプリでAI連携のバージョンを確認して更新する

アーカイブを開く前から使えるツールバーのリンクアイコンに連携操作をまとめる。アイコンのツールチップと読み上げラベルは **AIと連携…** とする。連携画面ではCodex DesktopとClaude Desktopの導入済みの版、同梱版、更新有無を表示する。利用者が選んだ更新操作は、現在の署名済みアプリに同梱したファイルを使う。[更新手順](../desktop-ai-setup.ja.md#ai連携のバージョン確認と更新)

Codexの更新は [ADR 0053](0053-install-codex-attachment-skill-from-macos.md) のXPCヘルパーと固定の保存先を再利用する。署名した同梱リソースに配布済み `SKILL.md` のバージョンとSHA-256を収録し、一致する既知の旧版だけを更新対象とする。ビルド23で導入した `0.1.0` もファイル内容から判定する。置き換える対象は `SKILL.md` だけとし、独自に編集されたスキル、リンク、周辺ファイル、Codexの設定を保持する。更新前に状態を再検査し、確定操作は原子的に行う。

Claudeの更新は [ADR 0051](0051-macos-claude-desktop-extension.md) と同じ拡張識別子と `archive_path` 設定を使う。同梱版は署名したリソースから、導入済みの版は現在のユーザーの既知の拡張マニフェストから取得する。アプリは導入済みのClaude設定を読み書きせず、同梱した `.mcpb` をClaude Desktopに渡す。インストールの確認と設定の移行はClaude Desktopが担当する。[ローカル拡張の更新](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)

Claude Desktopの保存先が変わった場合やマニフェストから版を確認できない場合は、連携画面に判定できない旨を表示する。保存した `.mcpb` はClaude Desktopの設定から選べる。
