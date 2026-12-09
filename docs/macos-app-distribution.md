# macOSアプリとQuick Lookの配布準備

2026-12-09（JST）。`Intelligent Archive.app` 0.2.0（ビルド2）と同梱のQuick Look拡張を、macOS 26.6.2 arm64とXcode 27.2でReleaseアーカイブにした。対象はmacOS 14.0以上のApple Silicon。今回の署名はローカルのad hocで、Developer ID署名・公証と、署名後のFinder実機再検証は承認後に行う。[配布全体の準備](release-distribution-signing.md)

## 実機で確認した内容

| 対象 | 現行のローカルID | 実測したエンタイトルメント | 既定ビルドのパス検出 → 変換後 |
|---|---|---|---:|
| アプリ本体 | `org.intelligentarchive.local.viewer` | App Sandbox、ユーザー選択ファイルの読み書き | 72 → 0 |
| Quick Lookプレビュー | `org.intelligentarchive.local.viewer.preview` | App Sandbox | 22 → 0 |
| Quick Lookサムネイル | `org.intelligentarchive.local.viewer.thumbnail` | App Sandbox | 22 → 0 |

ここでの件数は各実行ファイル中のホームディレクトリーパスの開始位置数。Release設定のHardened Runtimeが3本の実署名で有効で、署名のエンタイトルメントはプロジェクトのplistと一致した。既定ビルドの検出を確認してからSwift、Rust、C/C++のパス変換を適用したところ、UTF-8と両バイト順のUTF-16で全ルールが0件だった。ZIPに含まれるメタデータを含め、32ファイルすべてがパス検査に合格した。`.xcarchive` 内のアプリとZIP展開後のアプリは、いずれも `codesign --verify --deep --strict` に合格した。3本の実行ファイルは展開前後で全バイト一致した。

試験ZIPのSHA-256は `6d3ccbc4cabb1f7b4351b8af9adaa6f702da1a15d1570fb7670f8f6ff17a5e55`。アーカイブの構造とローカル署名を検証するための保管物である。`syspolicy_check notary-submission` はサンドボックス内で結果が得られず中止した。Gatekeeperによる配布時の判定は、正式な署名と公証を済ませた成果物で確認する。

## ローカル再現手順

リポジトリのルートで実行する。Xcodeと既存のRustツールチェーン・依存キャッシュを使う。Xcodeプロジェクトの既定値は変更せず、このアーカイブへの上書き設定だけを渡す。

```sh
root="$PWD"
mkdir -p "$root/target/phase5-distribution-signing"
out=$(mktemp -d "$root/target/phase5-distribution-signing/macos-app-rerun.XXXXXXXX")
export CARGO_NET_OFFLINE=true
export CARGO_PROFILE_RELEASE_DEBUG=0
export CARGO_TARGET_AARCH64_APPLE_DARWIN_RUSTFLAGS="--remap-path-prefix=$root=aiarc-app --remap-path-prefix=/Applications/Xcode.app=apple-sdk"
export CFLAGS_aarch64_apple_darwin="-ffile-prefix-map=$root=aiarc-app -ffile-prefix-map=/Applications/Xcode.app=apple-sdk"
export CXXFLAGS_aarch64_apple_darwin="$CFLAGS_aarch64_apple_darwin"
xcodebuild -project apps/macos/IntelligentArchive.xcodeproj -scheme 'Intelligent Archive' \
  -configuration Release -destination 'generic/platform=macOS' \
  -derivedDataPath "$out/DerivedData" -archivePath "$out/Local-Remapped-Rehearsal.xcarchive" \
  -disableAutomaticPackageResolution archive CODE_SIGN_STYLE=Manual CODE_SIGN_IDENTITY=- \
  CODE_SIGN_INJECT_BASE_ENTITLEMENTS=NO CLANG_MODULE_CACHE_PATH="$out/ModuleCache" \
  SWIFT_MODULE_CACHE_PATH="$out/ModuleCache" \
  "OTHER_SWIFT_FLAGS=\$(inherited) -file-prefix-map $root=aiarc-app -file-prefix-map /Applications/Xcode.app=apple-sdk"
app="$out/Local-Remapped-Rehearsal.xcarchive/Products/Applications/Intelligent Archive.app"
codesign --verify --deep --strict "$app"
for bundle in "$app" "$app"/Contents/PlugIns/*.appex; do
  name=$(/usr/libexec/PlistBuddy -c 'Print CFBundleExecutable' "$bundle/Contents/Info.plist")
  codesign --display --entitlements - --xml "$bundle"
  python3 -B script/check_release_paths.py "$bundle/Contents/MacOS/$name" \
    --forbid "$root" --forbid /Applications/Xcode.app
done
ditto -c -k --keepParent --sequesterRsrc "$app" "$out/Local-Rehearsal.zip"
```

## 正式署名の前後で確認すること

1. 配布名義とバンドルIDを承認する。ID変更時はアプリと2拡張のIDの関係、アーカイブのUTI `org.intelligentarchive.local.archive` を参照するアプリと拡張の設定を一緒に確認し、署名用アーカイブを作り直す。現行のローカルIDの採否は未決定。
2. Developer ID Applicationの証明書・対応する秘密鍵を用意した後、XcodeのDeveloper ID配布エクスポートで、3バンドルが同じTeam ID、各自のエンタイトルメント、Hardened Runtime、タイムスタンプで署名されることを確認する。手動で署名する場合は各 `.appex` を個別に署名し、親の `.app` を最後に署名する。`--deep` は署名後の検証に使用する。[Appleの配布署名手順](https://developer.apple.com/documentation/xcode/creating-distribution-signed-code-for-the-mac/)
3. 追加の修正が完了したら、署名したアプリと「アプリケーション」へのショートカットを読み取り専用DMGに入れ、DMGをDeveloper ID Applicationで署名する。送信の承認後に `notarytool` でDMGを送り、公証ログを保存する。受理されたDMGにチケットを添付・検証し、最終SHA-256を記録する。別のMacまたは製品未登録の環境でDMGから導入し、Finderの圧縮メニュー、一覧プレビュー、本文、サムネイルを確認する。 [Appleの配布形式ガイド](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution)・[Appleの公証手順](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow/)

## macOS専用の署名前配布候補

ビルド済みの配布物はmacOSに絞る。Apple Silicon向けの `Intelligent Archive.app` 0.2.0（Quick Lookプレビューとサムネイルを同梱）と `aiarc` CLI 0.1.0を、新しいローカル作業領域に固定した。各実行ファイルのSHA-256を既存の証跡に照合し、アドホック署名とローカルパスの検出0件を確認した。CLIはAPFS上で復号中断後の残留0 B、再試行と原本照合、既存出力と競合時の保持を再確認した。

アプリの最低ターゲットはmacOS 14.0、CLIのMach-Oの最低ターゲットはmacOS 11.0。この作業時点では仮IDを含む候補をmacOS 26.6.2 arm64で確認した。承認済みのIDで署名した履歴は下記に記載する。 [正式署名と公証の手順](release-distribution-signing.md)

## Developer ID署名済みのローカル候補

2026-12-09（JST）、開発者指定の `dev.domizo.intelligentarchive` を本体に反映し、プレビュー、サムネイル、UTType、CLI、DMGに対応する子IDを設定した。Xcode 27.2でローカルパスを変換してReleaseアーカイブを再ビルドした。アプリと拡張、固定済みCLIのコピー、CLI同梱DMGを既存のDeveloper ID Application証明書とセキュアタイムスタンプで署名した。 [採用した識別子](adr/0037-macos-distribution-identifiers.md)

| 公証前の候補 | SHA-256 |
|---|---|
| `Intelligent-Archive-macos-arm64.zip` | `e680cd31d407e5cf16d82bad4f3f45a61f1b6e755472422e3f5cb183aeedfb7b` |
| `aiarc-macos-arm64.dmg` | `6ccf5589f43756177218d89b44a7ce66737dace43740d91e9251c17983a49718` |

- 5件の厳密署名検証、埋め込み証明書との照合、セキュアタイムスタンプの確認に合格した。4実行ファイルでHardened Runtimeと想定どおりのエンタイトルメントを確認した。ZIPを展開して3バンドルの署名と全ファイルを照合し、DMGは読み取り専用でマウントしてCLIの一致と起動を確認した。展開したアプリの10ファイルとCLIのローカルパス検出は0件だった。
- ZIPから展開した署名済みアプリが既存の合成 `.aiarc` を開いたことを実行ログで確認した。旧開発版が既定のUTTypeに選ばれる環境だったため、旧開発版の登録だけを試験中に一時解除した。正式版が既定として解決され、Quick Lookのプレビューが署名済み拡張のプロセスで表示されることと、6件の256×256サムネイルを確認した。元の関連付けは試験後に復元した。
- 署名済みCLIで復号プロセスを途中停止し、名前付きの一時平文0 B、最終出力の不在、再実行時の原本照合、既存出力と競合ファイルの保持を確認した。fmt、Clippy、workspaceのテスト63件、releaseビルド、独立のループバックTLS試験も合格した。

候補と証跡のSHA-256は21件すべて一致した。Appleへの公証提出、チケット添付、配布時のGatekeeper検証、公開は今後の工程。

## 配布版のインストールと更新

GUI版の正式配布形式は、署名・公証済みのDMGとする。DMGを開き、`Intelligent Archive.app` を「アプリケーション」へドラッグして一度起動する。更新時は旧版を終了し、同じ場所のアプリを新版で置き換えてから起動する。新版は起動時にmacOSのサービス一覧を再読み込みする。CLIは別のDMGで配布する。 [Finderでの操作手順](phase5-finder-service.md)・[Appleのサービス登録手順](https://developer.apple.com/library/archive/documentation/Cocoa/Conceptual/SysServices/Articles/providing.html)

GUI版DMGのルートに製品のMITライセンス `LICENSE`、依存ライセンス `Third-Party Licenses`、英語の `Getting Started.md`、日本語の `初回設定.md` を配置する。両ライセンスはインストール後もアプリの `Contents/Resources` で確認できる。書き出したClaude拡張には製品の `LICENSE` と、同梱CLIの依存ライセンス `licenses/` を収録する。CLI用DMGの手順では製品の `LICENSE` と全機能付きCLIの依存ライセンスを同梱する。[英語ガイド](macos-local-ai-setup.en.md)・[日本語ガイド](macos-local-ai-setup.md)・[配布の署名手順](release-distribution-signing.md#承認後のmacosアプリ手順)

正式版は同じBundle ID `dev.domizo.intelligentarchive` と配布用のファイル名を使い、配布ビルドごとに `CFBundleVersion` を上げる。公開前に、公証済みDMGからの新規インストールと、同一IDの旧版を同じ場所で置き換える操作の両方を確認する。確認項目は通常のGatekeeper設定での起動、Finderの圧縮メニュー、`.aiarc` の関連付け、Quick Lookの表示とする。 [Appleのビルド番号仕様](https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundleversion)・[配布物の検証手順](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution)

2026-12-09、macOS実機で、アドホック署名した試験用の旧版を、同じ試験用Bundle IDと同じ配置先の新版に置き換えた。新版を起動すると、外部からサービス一覧を再読み込みせずに右クリックメニューが表示された。Finderからのアーカイブ作成と原本の全バイト一致も確認した。

## ビルド27の署名済みDMGと実機検証

2026-12-09（JST）、macOS 26.6.2 arm64・Xcode 27.2でIntelligent Archive 0.2.0のビルド27を作成した。GUI版DMGのサイズは12,765,530バイト。SHA-256は `fd6ada8df7dce7ff374338041d67467c9a16d40fa115d135cabf874cadc78a8f`。

| 検証 | 結果 |
| --- | --- |
| 署名と構成 | DMG・アプリ・Quick Look拡張2本・XPC・CLIの計6点でDeveloper ID ApplicationとAppleのセキュアタイムスタンプを確認。実行ファイル5点はHardened Runtimeが有効で、ビルド時のローカルパス検出は0件。アプリと拡張のDERエンタイトルメントは設定に一致し、デバッグ許可は0件。読み取り専用マウント、DMGチェックサム、アプリの厳密な入れ子署名検証に合格。 |
| 配布文書 | DMGとアプリ内のMIT本文をリポジトリと照合し、依存ライセンスおよび日英ガイドの内容も検証。書き出し用Claude拡張内のMIT本文と依存ライセンスも一致。 |
| インストールと起動 | このMacのユーザー用Applicationsで旧ビルド26を退避し、DMGからコピーしたビルド27に置き換えた。登録済みアプリが起動し、既存Basic 0.1の2件の項目を読み込んだことをアプリのログで確認。試料はバイト一致。 |
| FinderとQuick Look | 右クリックのサービス一覧に `Compress to .aiarc` が表示された。FinderのQuick Lookで `docs/a.txt` と本文 `hello` を表示。インストール先の拡張をOSが呼び出したことを確認し、試料で一覧の初回表示222.427 ms、256×256サムネイル生成75.67 msを記録した。 |
| 同梱CLIとMCP | 既存Basicの全データ検証と、合成ファイル2件の圧縮・展開・原本照合に合格。MCPの11ツールと27件の不正要求拒否も合格。Claude拡張を通信・書き込み禁止で実行し、`hello` と `docs/a.txt [0, 6)` を照合した。 |

Rustのfmt、Clippy、Releaseビルド、既定85件・全機能87件に合格。各テスト構成に既存の除外1件。署名分岐6件と依存ライセンス4件も合格し、`cargo deny` の4分類は合格、重複警告は既存の10件だった。

この上書き検証では公証前のローカルDMGを使用した。公証とダウンロードした配布物のGatekeeper判定は次節に記録した。ビルド27でのモデル推論と外部AIクライアントの再設定はこの上書き試験の範囲外。別配布の単体CLI用DMGは別工程で扱う。[公証とGatekeeperの説明](https://support.apple.com/en-us/102445)・[公証手順](release-distribution-signing.md)

## ビルド27の公証とGatekeeper検証

2026-12-10（JST）、照合済みのビルド27のコピーをAppleに公証提出した。結果は `Accepted` で、審査ログの指摘は0件。提出時のSHA-256は署名済み原本と一致した。最終成果物は `Intelligent-Archive-0.2.0-27-macos-arm64.dmg`。チケット添付後のSHA-256は `8945237a125c82a6a83887a8d73d36e769e521f04aba8bad390764350ba65cb8`。

| 確認 | 結果 |
| --- | --- |
| 公証チケットと署名 | チケットをDMGに添付し、`stapler validate`、DMGの厳密な署名検証、`hdiutil verify` に合格。元の署名済みDMGは保存し、元のSHA-256も再照合した。 |
| Gatekeeper | macOS 26.6.2で有効のまま、最終DMG、Safariで取得したDMG、インストール済みアプリがいずれも `accepted`、`source=Notarized Developer ID`。Safariはループバック配信から取得し、SHA-256と隔離属性を確認した。LaunchServicesでDMGを開き、アプリのコピー時は隔離属性を保持した。 |
| インストールと起動 | ユーザー用Applicationsの公証前のビルド27を退避し、公証済みDMGからコピーしたビルド27を配置した。インストール先の実行ファイルが起動し、合成Basicを開いて2件の項目を読み込んだことをログで確認した。元の試料はバイト一致。 |

検証環境はすでに開発版を使っていたこのMac。macOS 14実機、製品を初めて導入する別のMac、ネットワークを切った初回導入、および単体CLI用DMGは別の工程で扱う。GitHubへの公開は未実施。[AppleのGatekeeper検証手順](https://developer.apple.com/forums/thread/130560)

## ローカルAIを同梱したDMG候補

2026-12-09。バージョン0.2.0、ビルド4の `Intelligent Archive.dmg` を作成した。Developer ID Applicationで署名したアプリ、Quick Look拡張2本、ローカルAIのXPCとMCP対応CLI、Applicationsへのショートカット、`初回設定.md` を収録した。DMGと5つの実行ファイルを検証し、ビルド時のローカルパスの検出は0件だった。モデルとランタイムは初回設定ガイドに沿って各Macに用意する。[初回設定](macos-local-ai-setup.md)・[ADR 0042](adr/0042-distribution-local-ai.md)

このMacで読み取り専用のDMGからアプリを直接起動した。既存のBasic 0.1を開き、既定モデルの認識とファイル選択による設定を確認した後、日本語の質問で `hello` と `docs/a.txt [0, 6)` を画面で確認した。同梱CLIで改行を含む6バイトを照合し、アーカイブのSHA-256は既存の固定ベクトルと一致した。タイムスタンプ付きの再署名、公証、配布先でのGatekeeper確認は公開前の工程に残す。[実機試験・署名・SHA-256の記録](../benchmarks/results/ai-direct-macos-dmg.json)

## .aiarcの書類アイコン

既存のQuick Lookサムネイルと色を揃え、書類に緑のアーカイブ箱と「AIARC」を配置した。透明なPNGを組み込み画像生成で制作し、macOS標準の `sips` と `iconutil` で16〜1024 pxの表現を持つICNSに変換した。アプリの書類型とエクスポートするUTTypeの両方から同じICNSを参照する。 [制作元PNG](../apps/macos/Artwork/AIARC.png)・[macOSリソース](../apps/macos/App/AIARC.icns)・[Appleの書類アイコン仕様](https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundledocumenttypes/cfbundletypeiconfile)

アプリ本体の `CFBundleIconFile` からも `AIARC.icns` を参照する。ビルド3に更新したmacOS 26.6.2 arm64の「ログイン項目と機能拡張」で、Intelligent Archiveの行に同じ絵柄が表示されることを確認した。 [アプリアイコンの設定](https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundleiconfile)

2026-12-09、macOS 26.6.2 arm64でReleaseアーカイブをローカルのアドホック署名で再ビルドした。同梱リソースと元のICNSはバイト一致し、署名の厳密検証も通過した。検証用アプリが既定の `.aiarc` ハンドラーになる状態でAppKitが返した書類アイコンとUTTypeアイコンを128 pxに描画し、同梱画像との差がどちらも0であることを確認した。試験前の関連付けは復元済み。

Quick Look拡張2本は変更前のアドホック版と全ファイルが一致した。このビルドのQuick Lookサムネイル要求はタイムアウトと生成エラーで終了した。その後、Developer IDで署名したビルド27ではOS経由のプレビューとサムネイルに合格した。[ビルド27の検証記録](#ビルド27の署名済みdmgと実機検証)

生成に使ったプロンプト

```text
Use case: logo-brand. Asset type: a single macOS Finder document icon for the Intelligent Archive .aiarc file format. Make a polished, simple upright white document with a folded upper-right corner. Center a bold archive-box symbol, an emerald lid on a deep teal container with one rectangular mint handle cutout. Place the small exact label “AIARC” in a deep teal footer stripe at the bottom of the page. Use deep teal #13383B and mint #ADDECA to match the existing visual identity, with a warm off-white page, a crisp outer edge and very subtle dimensional shading. Front-facing, balanced and centered on a square canvas. Keep about 10 percent transparent padding and a broad, recognizable silhouette that also reads at 16–32 pixels. Genuine transparent background, clean alpha outside the icon, no background decoration, no badges, no other text. Render the document icon as the whole subject.
```
