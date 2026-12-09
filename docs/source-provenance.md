# macOSビルド27に対応するソース

Intelligent Archive 0.2.0（ビルド27、Apple Silicon）の公証済みGUI版に対応するソース。アプリ、Quick Look拡張2本、ローカルAIのXPC、MCP対応CLIは、このソース構成からビルドする。原本として使う固定試料と回帰テストも収録している。[macOSの配布手順](macos-app-distribution.md)・[ビルド設定](../script/build_macos_candidate.sh)

| 照合項目 | 値 |
| --- | --- |
| macOSとXcode | macOS 26.6.2 arm64、Xcode 27.2（27B52） |
| Rust | rustc 1.100.1 |
| `Cargo.lock` のSHA-256 | `6ec8d2f70a99f788bf0cad72c7319b8af208f07ef3ce1907d7fc69027105f29f` |
| チケット添付済みGUI版DMGのSHA-256 | `8945237a125c82a6a83887a8d73d36e769e521f04aba8bad390764350ba65cb8` |

## ビルド内容の照合

macOSのRust Coreは `aiarc-ffi` の既定構成、同梱CLIは `aiarc-cli` の `mcp` 機能でビルドする。署名と公証チケットは配布工程で付与するため、ソースからのローカルビルドでは実行コードを照合する。コンパイラが使うソースパスやツールチェーンの違いも再ビルド結果に影響する。[Coreのビルド設定](../script/build_macos_core.sh)・[CLIのビルド設定](../script/build_release_cli.py)・[署名と公証](release-distribution-signing.md)

公開用ソースから再ビルドし、アプリ、Quick Look拡張2本、XPC、MCP対応CLIの `__TEXT,__text` をビルド27と照合した。アプリとQuick Lookプレビュー拡張では、Swiftの生成コードにソースパス長に応じて変わる命令が各1個あった。コンパイラから見えるパス長をそろえたビルドで、この2点も一致した。

公証済みDMGで使った日英の初回設定ガイド、製品のMITライセンス、依存ライセンスの生成処理を収録した。検証結果の要約と共有できる計測値は残し、実機固有の証跡は公開用ソースの範囲から除いた。[英語ガイド](macos-local-ai-setup.en.md)・[日本語ガイド](macos-local-ai-setup.md)・[MITライセンス](../LICENSE)

## Windows実機試験を再実行する場合

機器を照合する実機プローブと結果検証ツールを実行する場合は、対象PCのIPv4アドレスをローカルの環境変数 `AIARC_WINDOWS_TEST_ADDRESS` に設定する。Windowsでは環境変数を設定したPowerShellから検証用の `START-*.cmd` を起動する。結果を照合する側も同じ値を設定する。アドレスはリポジトリに保存せず、過去の実機証跡を再検証する場合は手元に保管してある原本を使う。
