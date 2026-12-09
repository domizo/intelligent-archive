# 正式配布に向けたコード署名・公証の準備

2026-12-09（JST）。macOSのCLI・アプリ・Quick LookとWindows x64 CLIを対象に、必要な証明書、署名と検証の順序、ローカルで再現できる工程を確認した。既存の配布候補はSHA-256で再照合し、署名試験には別のコピーを使用した。[固定済みCLIと検証証跡](phase5-public-build.md)

## 証明書と承認が必要な工程

| 対象 | 必要な証明書と条件 |
|---|---|
| macOSのCLI・`.app`・`.appex`・署名する`.dmg` | Mac App Store外で配布するための **Developer ID Application**。個人でもApple Developer Programに加入でき、Account Holderが証明書を作成できる。公式の年会費は99米ドルまたは現地通貨相当。署名する実行ファイルにはHardened Runtimeとセキュアタイムスタンプを使い、`get-task-allow=true` を含めない。[Appleの登録案内](https://developer.apple.com/help/account/membership/program-enrollment/)・[証明書](https://developer.apple.com/help/account/certificates/create-developer-id-certificates/)・[公証の要件](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution) |
| macOSの`.pkg`を選ぶ場合 | 中のCLI・アプリにDeveloper ID Application、インストーラー自体に **Developer ID Installer**。今回はDMGでローカル梱包を確認した。[Appleの配布パッケージ手順](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution) |
| Windows x64 CLI（`.exe`） | Windowsが信頼するCAの **コード署名証明書** と、CAの要件を満たすハードウェアで保護された鍵。SignToolでAuthenticode署名とRFC 3161のSHA-256タイムスタンプを付け、Windows上の既定Authenticodeポリシーで検証する。[Windows手順と個人での選択肢](windows-code-signing.md)・[Microsoft SignTool](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool)・[CA/Browser Forum](https://cabforum.org/working-groups/code-signing/requirements/) |

Microsoft Artifact SigningのPublic Trustは、個人開発者の場合、現行の公式要件では米国・カナダに限られる。日本在住の個人として申請する場合は、個人名義を扱う公開CAが比較対象になる。証明書に表示する発行者名、本人確認、費用、鍵の保管方法を選んでから申請する。[Microsoftの地域要件](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart)・[Windows手順](windows-code-signing.md)

Apple Developer Programへの加入、証明書の申請・取得、正式なBundle IDや配布IDの決定、外部署名サービスの契約、公証ファイルのAppleへの送信は事前承認の対象。今回、これらの手続きとGitHubへの公開は行っていない。

## macOS CLIのローカル検証

このMacでは有効なコード署名IDは0件だった。Xcodeの `notarytool` と `stapler` は利用できる。固定済みCLIのコピーにアドホック署名とHardened Runtimeを適用し、厳密検証、1バイト変更したコピーの拒否、ローカルパス検出0件、復号途中の強制終了後の残留0 B、再実行と原本照合、既存出力と後発競合の保持を確認した。試験用DMGを作成してチェックサムを検証し、読み取り専用でマウントして同梱CLIが一致すること、署名検証と `--version` が成功することを確認した。

| ローカル成果物 | SHA-256 |
|---|---|
| 元のmacOS arm64 CLI | `0a60fddb202091ac9dd7e17ec13c3535971a69e460a7aa3c04ad7399fc77f7e8` |
| Hardened Runtime付きアドホック署名の試験用CLI | `8d172205b33285677d467a5abb25b83301d47e4b10d40ebaea47e23ed6ffbe07` |
| 中身を再照合した試験用DMG | `d76ad5eb650375c92009e5c339ad18506966f495d17e82f166d564fa302d30f4` |

アプリとQuick Lookの2拡張は、ビルド時のパスを仮想名に変換したReleaseアーカイブでそれぞれパス検出0件だった。既存のApp Sandboxとファイルアクセスのエンタイトルメント、Hardened Runtime、ZIP展開後の入れ子の署名を確認した。正式署名を手動で行うときは、拡張を個別に署名してからアプリ本体を署名する。[アプリとQuick Lookの署名準備](macos-app-distribution.md)・[Appleのコード署名手順](https://developer.apple.com/documentation/xcode/creating-distribution-signed-code-for-the-mac/)

Windowsでは固定済みPEのコピーに試験用の証明書でAuthenticode署名を付け、試験用CAを明示した検証に合格した。未署名・信頼外の試験用署名・署名対象の改変は、ローカルの検証ツールが拒否した。正式なCAの証明書とタイムスタンプ、Windows本来の信頼判定は正式署名後に確認する。[Windowsの実測とSignTool手順](windows-code-signing.md)

## 承認後のmacOSアプリ手順

承認済みのDeveloper ID Applicationの証明書名またはSHA-1フィンガープリントを `AIARC_DEVELOPER_ID` に指定し、`./script/build_macos_candidate.sh <新規出力.dmg>` を実行する。同梱CLI、ローカルAIのXPC、Quick Look拡張2本、アプリ、DMGの順に署名する。署名後に各成果物を厳密に検証し、Appleが署名した `Timestamp=` を確認する。署名エラーやタイムスタンプ欠落時は指定した出力先にDMGを置かない。署名IDの未設定または `-` はローカル試験用のアドホック署名を選ぶ。タイムスタンプの取得にはAppleとの通信が必要で、公証提出は別の工程で行う。[署名スクリプト](../script/macos_signing.sh)・[Appleのタイムスタンプ仕様](https://developer.apple.com/documentation/technotes/tn3161-inside-code-signing-certificates/)

依存ライセンスの生成には、`Cargo.lock` に対応するローカルのCargoキャッシュと、ビルドと同じRustツールチェーンの `rust-docs` コンポーネントが必要。ビルド環境に用意した後、配布用のファイル一覧、ライセンス本文、SHA-256をオフラインで収集する。[生成スクリプト](../script/stage_dependency_notices.py)

## 承認後のmacOS CLI手順

Developer ID署名を済ませたmacOS候補の実測値と照合結果は配布準備ページに記録した。 [署名済みのローカル候補](macos-app-distribution.md#developer-id署名済みのローカル候補)

Developer ID Application証明書と対応する秘密鍵が利用可能な状態で、承認済みの署名IDと識別子を指定する。現在の固定依存からCLIを全機能付きでビルドし、同じ構成の依存ライセンスを梱包する。公証チケットはCLIを同梱したDMGに添付する。[Appleの梱包手順](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution)・[公証チケットの添付](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow/)

```bash
# 承認済みの証明書と識別子を環境に設定してから実行
set -euo pipefail
: "${AIARC_DEVELOPER_ID:?Developer ID Applicationの署名ID}"
: "${AIARC_CLI_SIGNING_ID:?承認済みのCLI識別子}"
test "$AIARC_DEVELOPER_ID" != -
if [[ -x .local-ia/cargo/bin/cargo ]]; then source .local-ia/env; fi
source ./script/macos_signing.sh
configure_macos_signing
mkdir -p target
work=$(mktemp -d "$PWD/target/distribution-cli.XXXXXXXX")
mkdir "$work/payload"
python3 -B script/build_release_cli.py --target aarch64-apple-darwin --target-dir "$work/build"
candidate="$work/build/aarch64-apple-darwin/release/aiarc"
install -m 0755 "$candidate" "$work/payload/aiarc"
install -m 0644 LICENSE "$work/payload/LICENSE"
sign_macos_artifact "$work/payload/aiarc" --options runtime --identifier "$AIARC_CLI_SIGNING_ID"
python3 -B script/check_release_paths.py "$work/payload/aiarc" --forbid "$PWD"
python3 -B script/stage_dependency_notices.py --cli-features all --cli-only \
  --output "$work/payload/Third-Party Licenses"
hdiutil create -format UDZO -fs HFS+ -volname 'Intelligent Archive CLI' \
  -srcfolder "$work/payload" "$work/staged.dmg"
sign_macos_artifact "$work/staged.dmg" --identifier "${AIARC_CLI_SIGNING_ID}.dmg"
hdiutil verify "$work/staged.dmg"
mv "$work/staged.dmg" "$work/aiarc-macos-arm64.dmg"
```

公証認証は、承認後に `notarytool store-credentials` の対話入力でキーチェーンに保存できる。Apple AccountとTeam IDを指定し、アプリ用パスワードはプロンプトで入力する。`store-credentials` は既定でAppleに認証を検証する。秘密値をコマンド引数や作業ログに記録しない。[Appleの公証コマンド手順](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow/)

```sh
# Appleへの送信が承認された後。上の手順と同じ作業領域を使う
: "${AIARC_NOTARY_PROFILE:?承認済みのキーチェーンプロファイル}"
image="$work/aiarc-macos-arm64.dmg"
xcrun notarytool submit "$image" --keychain-profile "$AIARC_NOTARY_PROFILE" \
  --wait --output-format json > "$work/notary-result.json"
submission_id=$(plutil -extract id raw -o - "$work/notary-result.json")
xcrun notarytool log "$submission_id" --keychain-profile "$AIARC_NOTARY_PROFILE" \
  "$work/notary-log.json"
test "$(plutil -extract status raw -o - "$work/notary-result.json")" = Accepted
# notary-log.jsonの理由・警告を確認してからチケットを添付
xcrun stapler staple "$image"
xcrun stapler validate "$image"
spctl --assess --type open --context context:primary-signature --verbose=2 "$image"
shasum -a 256 "$work/payload/aiarc" "$image"
```

正式版のSHA-256は署名・タイムスタンプ・チケット添付後に固定する。最終パッケージを開いた状態で署名とパスを照合し、CLIの復号・再実行、アプリの起動とFinderのプレビュー・サムネイルを確認する。Windowsは正式にタイムスタンプを付けたEXEでSignTool、Windowsの発行元表示、固定NTFSでの再実行を確認する。[Windowsの正式手順](windows-code-signing.md)

## 証跡の照合

macOS CLI、macOSアプリ、Windows CLIの各試験結果と成果物をローカルに保存した。保管先のルートで `shasum -a 256 -c SHA256SUMS` を実行できる。macOSで再実行した既定構成のワークスペーステストは63件合格、独立HTTP TLS試験1件は除外。fmt、Clippy、オフラインのreleaseビルドも成功した。
