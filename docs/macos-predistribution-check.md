# macOS配布用データの作成前点検

## 2026-12-10の再点検

Apple Silicon実機のmacOS 26.6.2で、Intelligent Archive 0.2.0（ビルド27）、現行ソース、既存の署名済みDMGを照合した。ローカルの配布候補を作成するうえで支障となる問題は見つからなかった。今回の作業は点検と記録まで。[既存DMGの署名・作成記録](macos-app-distribution.md#ビルド27の署名済みdmgと実機検証)

| 項目 | 2026-12-10の結果 |
| --- | --- |
| DMGとインストール済みアプリ | 記録のSHA-256とDMGのチェックサムが一致。読み取り専用でマウントし、インストール済みアプリと全ファイルが一致した。DMG、アプリ、Quick Look拡張2本、XPC、CLIの計6点のDeveloper ID Application署名とセキュアタイムスタンプを再検証した。実行ファイル5点のHardened Runtimeを確認し、ビルド時のローカルパス検出は0件。 |
| 現行ソースとの照合 | 現行ソースから再ビルドした実行ファイルのコードセクションを比較し、アプリ・拡張2本・XPC・MCP対応CLIの5点がビルド27と一致した。DMGとアプリ内のMITライセンス、日英ガイド、依存表示も照合した。 |
| Quick Lookと各種プレビュー | インストール先の拡張が既存試料を処理し、初回一覧表示204.421 ms、256×256サムネイル21.48 msを記録。通信と書き込みを禁止した個別試験で、99件の段階読み込み、画像、MP4・MOVの再生とシーク、テキスト表示、PDFページ切り替えが合格。 |
| AI直接アクセスと復号 | 同梱CLIでMCP 11ツールと不正要求27件の拒否を再確認。Claude拡張の同梱CLIと、アプリ同梱ローカルAIの実行スクリプトで、原本 `docs/a.txt [0, 6)` の `hello` を確認。合成192 MiBの復号中断をAPFS上で試し、名前付き一時平文0 B、再実行時の原本一致と既存・競合出力の保持を確認した。 |
| 回帰と依存 | Rustのfmt、Clippy、Releaseビルド、既定85件・全機能87件、署名分岐6件・依存表示4件に合格。独立HTTP TLS試験は各構成で既存の除外1件。12月7日のローカルRustSec DBで製品312件・fuzz用87件に該当なし。12月7日以降に公開された項目も固定依存と追加照合した。両ロックに含まれた `serde_json` 1.0.157は該当3件の修正範囲に入る。cargo-denyの4分類は合格、依存の重複警告は既存の10件。[RustSecの公開一覧](https://rustsec.org/advisories/) |

再点検後にApple公証、チケット添付、このMacでダウンロードしたDMGのGatekeeper判定と起動を別工程で完了した。新規環境でのインストール確認は残る。アプリ・拡張・XPCのMach-Oは最低macOS 14.0で、確認実機はmacOS 26.6.2。ソース公開は初回コミットの対象を確定し、公開候補にある実機のローカルパスやプライベートLAN情報を除いた上で行う。証跡ZIPは42件を調べ、うち18件にこれらの情報があった。[Apple公証とGatekeeperの結果](macos-app-distribution.md#ビルド27の公証とgatekeeper検証)・[ソース公開前の確認](#ソースを公開する前の追加確認)

再点検のログはローカルの `target/macos/final-audit-2026-12-10` に保存した。

## 2026-12-09のビルド26点検

2026-12-09（JST）にApple Silicon実機のmacOS 26.6.2で、Intelligent Archive 0.2.0（ビルド26）と当時のソースを点検した。アプリとQuick Look拡張2本、ローカルAIのXPCは、インストール済みの実行ファイルとローカルビルドのMach-O UUIDが一致した。

**動作の最終点検は合格。** 有効なDeveloper ID Application署名IDはこのMacに1件あった。点検対象のビルド26はHardened Runtime付きのアドホック署名で、記録とSHA-256が一致した既存のGUI用DMGにはビルド4が収録されている。[配布候補の履歴](macos-app-distribution.md#ローカルaiを同梱したdmg候補)

## 機能と安全性の検証結果

| 項目 | 結果 |
|---|---|
| Rust | `cargo fmt`・Clippy・Releaseビルドが合格。既定85件、全機能87件が合格し、各構成に既存の除外1件。 |
| FinderとQuick Look | Finder試料6件、Quick Lookスナップショット48件、アプリモデル21件が合格。読み取り専用7件、プレビュー描画8件、OSのサムネイル7件も合格。システムのQuick Lookホストが、現行インストール先の拡張を使ったことをIPCで確認。 |
| アーカイブのプレビュー | 書き込みと通信を禁止した試験で、画像、MP4・MOVの再生とシーク、テキストの表示と上限、PDFページ切り替え、不正な入力の拒否を確認。試料のSHA-256は前後で一致。 |
| CodexとClaude | スキル更新11件、Claudeの版確認12件、Codex設定プロンプト試験に合格。Codex Desktop同梱のapp-serverが有効なスキルを1件検出。Claude用 `.mcpb` の署名と同梱CLIの一致を確認し、MCPが `docs/a.txt` の原本 `[0, 6)` を返した。CLIのMCP回帰では11ツール、27件の不正な要求の拒否を確認。 |
| 復号の中断と復旧 | 同梱CLIで192 MiBの合成データをAPFS上で復号し、試験用プロセスを途中で停止した。名前付き平文の残留は0 B。再実行した出力と原本が一致し、既存出力と処理中に作られた同名ファイルを保持した。 |
| 依存関係 | 2026-12-07のローカルRustSecデータベースで、`Cargo.lock` の312依存に既知の脆弱性0件。`cargo deny` のオフライン検査は合格し、依存の重複警告は10件。公開時にはその時点のアドバイザリでも確認する。 |
| ドキュメント | 日英READMEのローカルリンク94件、日英デスクトップ連携ガイドの32件を確認。英語版の画面画像5枚を読み取れた。 |

復号試験は、APFSで試験用プロセスを停止した直後に、出力先から参照できるファイルを対象とする。電源断、ストレージの残留、バックアップへのコピーは対象範囲外。クラウドモデルを使うCodex・Claudeの連携と、質問やアーカイブをMac内で扱うアプリ内のローカルAIは、それぞれの利用手順を参照する。[復号時の一時平文対策](phase5-decrypt-mitigation.md)・[AI連携とデータの取り扱い](desktop-ai-setup.ja.md#chatgptの通常チャットとデータの取り扱い)

## 配布準備の対応

1. **セキュアタイムスタンプ。** Developer ID Applicationを指定する工程で、CLI・XPC・拡張・アプリ・DMGごとにセキュアタイムスタンプを付け、Appleの信頼要件、選択した証明書、時刻の有無を検証する。実際の配布候補の作成時に、パス検査、正式署名、SHA-256の固定を行う。[候補作成スクリプト](../script/build_macos_candidate.sh)・[Appleの公証要件](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)
2. **ライセンスの表示。** 製品ライセンスはMITに決定した。固定依存と配布する機能構成から依存ライセンス表示を生成し、GUI版DMG・アプリ・CLI用DMG・書き出し用のClaude拡張に配置する。[依存ライセンスの生成処理](../script/stage_dependency_notices.py)・[製品ライセンスの決定](product-license-options.md)
3. **初回設定。** 英語と日本語のガイドを用意し、Applicationsへのドラッグ、表示言語の設定、Codex・Claudeの導入と更新、任意のローカルAIの準備を記載した。[英語ガイド](macos-local-ai-setup.en.md)・[日本語ガイド](macos-local-ai-setup.md)

ビルド27で、実際のDeveloper ID署名、セキュアタイムスタンプ、DMG、実機での上書き更新と主要機能の動作を確認した。公証後に、このMacでダウンロードしたDMGのGatekeeper判定と起動も確認した。GUIはApple Silicon・macOS 14.0以上を対象とする。今回の実機はmacOS 26.6.2で、macOS 14の新規導入は未検証。Windowsの署名と公開は保留を継続する。[ビルド27の公証と検証](macos-app-distribution.md#ビルド27の公証とgatekeeper検証)

## ソースを公開する前の追加確認

現在のGit作業ツリーには初回コミットがない。配布版と再現できるソースを対応づけるため、公開対象を選んで固定する。リポジトリ候補に含まれる一部のMarkdown、実測JSON、証跡ZIPには実機のローカルパスやプライベートLANの情報があり、履歴ドキュメントにはローカル専用の成果物へのリンクもある。これらを公開対象から外すか、共有用に整えた証跡とリンクに差し替える。[証跡の取り扱い](independent-security-review-handoff.md)

試験ログはローカルの `target/pre-distribution-review` に保存した。
