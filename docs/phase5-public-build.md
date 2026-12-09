# ローカルパスを除いた公開用CLI候補

2026-12-09（JST）。一時平文対策を含む `aiarc 0.1.0` を、固定済みのソースと依存から全機能を有効にしてオフラインで再ビルドした。RustとC/C++にビルド時の絶対パスを仮想名へ変換する設定を適用し、リリースのデバッグ情報とシンボルを除去した。[ADR 0036](adr/0036-release-build-paths.md)・[ソースと依存の固定記録](phase5-local-release-candidate.md)

## ビルドと検証

| 対象 | CLIのSHA-256 | ローカルパス検出 | 一時平文対策 |
|---|---|---:|---|
| macOS 26.6.2 arm64／APFS | `0a60fddb202091ac9dd7e17ec13c3535971a69e460a7aa3c04ad7399fc77f7e8` | 0件 | 実機で合格 |
| Linux x86_64／ext4 | `d7bb262b41f6695ac51d03c8b67e412674f97c73a20f037fc84b44de326f300b` | 0件 | Debian 12.15のネットワーク無効コンテナーで合格 |
| Windows 11 x64／固定NTFS | `d728e6d3cdeadb0807d639e40b87566e3e162b6a72e84290e35bcff5ea5bf35b` | 0件 | Macでクロスビルドし、Windows実機で合格 |

ビルドルート、依存、ツールチェーン、ホーム・一時ディレクトリーのパスを、UTF-8・UTF-16LE・UTF-16BEで検査した。同じ検査で旧CLIは3環境ともパスを検出し、新CLIでは0件だった。配布アーカイブを展開し、実測済みCLIと全バイトが一致することも確認した。[パス検査スクリプト](../script/check_release_paths.py)

192 MiBの合成原本を使い、復号途中の書き込みを観測してから試験プロセスを強制終了した。観測した一時ファイルはmacOSとLinuxで各262,144 B、Windowsで7,340,032 Bだった。3環境とも名前付き平文と最終出力が残らず、同じ出力先への再試行でアーカイブと原本が全バイト一致した。既存出力と処理中に作成された同名ファイルは終了コード7で保持された。Windowsの返却ZIPもキットとCLIのSHA-256に照合した。物理電源断とストレージ上の残留データは検証範囲外。[検証方法](phase5-decrypt-mitigation.md)

macOSではfmt、Clippy、リリースビルドが成功した。既定のワークスペーステスト63件・全機能64件が合格し、独立起動用HTTP TLS試験1件は各構成で除外された。Linuxの対象Rustテスト2件と、旧版固定ベクトルの署名・認証・復号は合格した。Windows用CLIはWine 11.0でも旧版固定ベクトルを復号し、完全検証と全バイト一致、既存出力の保持を確認した。

## 保管と再検証

実行ファイル、CLIだけを収録したアーカイブ、パス検査、実機・実行環境の検証証跡を `.local-ia/public-build-candidate-2026-12-09` に保管した。固定先のルートで `shasum -a 256 -c SHA256SUMS` を実行できる。`SHA256SUMS` 自体のSHA-256は `75b44e16e7cb7522613401913713d4be6b476c4939349b84a3d5803e0ce3cd0d`。証跡のログとWindowsのキット・返却物はローカル保管用。正式な製品署名・公証は未実施。GitHubには公開していない。

固定した依存ディレクトリーと、対象に応じたRust・ネイティブツールチェーンを利用して、以下のように再ビルドできる。Linuxは `x86_64-unknown-linux-gnu`、Windowsは `x86_64-pc-windows-gnullvm` を指定し、Windowsクロスビルド時はLLVM-MinGWの `CC`、`AR`、リンカーを設定する。SDKやコンパイラーを独自の場所に配置している場合は、そのディレクトリーを `--remap-root` と `--forbid` に指定する。[共通ビルドスクリプト](../script/build_release_cli.py)

```sh
python3 -B script/build_release_cli.py \
  --target aarch64-apple-darwin --target-dir target/public-cli \
  --vendor-dir .local-ia/release-candidate-decrypt-mitigation-2026-12-09/dependencies/vendor \
  --remap-root "$(xcrun --show-sdk-path)"
python3 -B script/check_release_paths.py \
  target/public-cli/aarch64-apple-darwin/release/aiarc \
  --forbid "$PWD" --forbid "$(rustc --print sysroot)" \
  --forbid "$(xcrun --show-sdk-path)"
```
