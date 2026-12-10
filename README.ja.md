<div align="center">

<img src="docs/assets/readme/app-icon.png" width="96" height="96" alt="">

# Intelligent Archive

**アーカイブを展開せずに、プレビューと検索。**

多数のファイルを1つの `.aiarc` に可逆圧縮。連携したCodexやClaudeは、その1ファイルから必要な内容を読めます。

<p>
  <a href="https://github.com/domizo/intelligent-archive/releases/tag/v0.2.0"><img src="docs/assets/readme/badge-release-ja.png" height="26" alt="リリース v0.2.0"></a>
  <a href="#codexとclaudeでアーカイブを読む"><img src="docs/assets/readme/badge-ai.png" height="26" alt="Codex・Claude連携"></a>
  <a href="LICENSE"><img src="docs/assets/readme/badge-license-ja.png" height="26" alt="MITライセンス"></a>
</p>

[![macOS版をダウンロード（Apple Silicon、macOS 14以降）](docs/assets/readme/download-macos-ja.svg)](https://github.com/domizo/intelligent-archive/releases/download/v0.2.0/Intelligent-Archive-0.2.0-27-macos-arm64.dmg)

[Windows x64版CLI（.zip）](https://github.com/domizo/intelligent-archive/releases/download/v0.2.1/aiarc-v0.2.1-windows-x86_64.zip) · [Linux x86_64版CLI（.tar.gz）](https://github.com/domizo/intelligent-archive/releases/download/v0.2.1/aiarc-v0.2.1-linux-x86_64.tar.gz) · [CLIの使い方とSHA-256](https://github.com/domizo/intelligent-archive/releases/tag/v0.2.1)

[English](README.md) · **日本語**

[CodexとClaudeで読む](#codexとclaudeでアーカイブを読む) · [クイックスタート](#クイックスタート) · [macOSアプリ](#macosアプリとfinder) · [ローカルAIとMCP](#ローカルaiとmcp) · [対応環境](#対応環境) · [利用ガイド](docs/usage.md)

</div>

![深緑のアーカイブケースから淡い緑の薄い一片が引き出されている](docs/assets/readme/intelligent-archive-hero.webp)

> 公証済みのmacOS版DMGは、Apple Silicon実機でGatekeeper判定とインストール確認に合格しました。[リリースノートとSHA-256](https://github.com/domizo/intelligent-archive/releases/tag/v0.2.0)・[DMGの検証結果](docs/macos-app-distribution.md#ビルド27の公証とgatekeeper検証)

## できること

- **必要な範囲を読む。** 一覧はメタデータから取得し、原本を読むときは対象範囲に重なる圧縮チャンクを処理します。ファイル単位の展開もできます。
- **探して、内容を見てから取り出す。** macOSアプリで `.aiarc` を開いてパスを検索するか、Finderでスペースキーを押してQuick Lookで一覧を開けます。どちらも既存のBasicから、ディスクに展開せずに対応画像を表示し、動画を再生・シークし、テキストの先頭64 KiBまでを読めます。アプリでは対応するPDFのページも切り替えられます。
- **検索結果から原本に戻る。** ファイル名での検索や、範囲を絞った本文検索ができます。CLI・MCPから原本バイトを取得し、macOSのローカルAI画面では参照したパスとバイト範囲を確認できます。

## CodexとClaudeでアーカイブを読む

連携を設定したら、Codex DesktopのローカルチャットにBasic `.aiarc` を1つ添付するか、Claude DesktopのIntelligent Archive拡張で1つ選びます。そのアーカイブを検索し、根拠となる原本のパスとバイト範囲も示すよう依頼できます。

既存のBasic `.aiarc` をそのまま使えます。一覧はメタデータから取得し、原本の範囲を指定して読むときは、必要な圧縮チャンクを読み込みます。索引のないBasicでも、対象を絞って本文を検索できます。[直接アクセスの仕様](spec/ai-access.md)

macOSのローカルAI同梱版で、ツールバーの**リンクアイコン**を押します。アーカイブを開く前から操作できます。Apple Silicon Macでソースから作る場合は、Xcode、Rust、Python 3を用意し、`./script/build_and_run.sh --build-local-ai` を実行します。生成された `target/macos/local-ai/Intelligent Archive Local AI.app` を `~/Applications/Intelligent Archive.app` にコピーして開くと、Codexが同梱の `aiarc` を見つけられます。[詳しい連携手順](docs/desktop-ai-setup.ja.md)

### Codex Desktop

1. リンクアイコンから **Codex Desktop → 添付用スキルをインストール** を選びます。
2. Codex Desktopで実行先を **このコンピュータ（This computer）** にし、チャットに `.aiarc` をドロップして検索を依頼します。スキルを明示する場合は `$intelligent-archive` と入力します。[添付の手順と検証結果](docs/desktop-ai-setup.ja.md#codex-desktopで添付したアーカイブを読む)

信頼済みのローカルプロジェクトで同じアーカイブを繰り返し使う場合は、Intelligent Archiveで対象を開き、CodexタブからMCPの設定文をコピーできます。[CodexのMCP設定](docs/desktop-ai-setup.ja.md#開いているアーカイブの設定をコピー)

### Claude Desktop

1. リンクアイコンから **Claude Desktop → Claude Desktopで開く** を選び、Claude側で **Install** を承認します。
2. 拡張の **Archive (.aiarc)** でアーカイブを1件選んで保存します。チャットの **＋ → Connectors** に **Intelligent Archive** があることを確認し、検索を依頼します。ローカルMCP拡張は選択したファイルだけを読み取れます。[拡張の導入手順と検証結果](docs/desktop-ai-setup.ja.md#claude-desktopに拡張をインストールする)

Claudeの通常チャットに、小さなBasic試料を直接添付して読めたことも確認しました。この方法ではアーカイブ全体がClaudeへアップロードされます。`.aiarc` はClaudeの公式対応形式一覧には掲載されていません。デスクトップ連携で取得した抜粋も、クラウドモデルを使う場合はモデルに送られることがあります。[Claudeの直接添付試験](docs/desktop-ai-setup.ja.md#claude-desktopでの直接添付)・[Claudeの対応形式](https://support.claude.com/en/articles/8241126-upload-files-to-claude)

### 検索を試す・連携を更新する

[Basicの試料](fixtures/basic-0.1.aiarc)をCodexに添付するか、Claudeの拡張で選びます。「`docs/` から `hello` を探し、末尾の改行を含めた原本パスとバイト範囲を示して」と依頼すると、`docs/a.txt` が見つかります。一致範囲は `[0, 5)`、原本の6バイトは `[0, 6)` です。範囲は0始まりで末尾を含みません。

ビルド24以降では、連携画面で**導入済みの版と同梱版**を比較できます。更新がある場合は **添付用スキルを更新** または **Claude Desktopで更新…** を選びます。Claudeでは更新の承認が必要です。実機の更新試験では、両方の既存設定が保持されました。[更新手順と検証結果](docs/desktop-ai-setup.ja.md#ai連携のバージョン確認と更新)

## クイックスタート

配布済みCLIを使うと、Rustを導入せずにサンプルアーカイブを検証・展開できます。[Linux x86_64](docs/usage.md#linux-x86_64)・[Windows x64](docs/usage.md#windows-x64)

### ソースからビルドする

RustとCコンパイラを用意し、リポジトリのルートで実行します。以下はmacOS・Linuxのシェルの例です。サンプルのBasicアーカイブを使うため、モデルや索引の準備は不要です。[ビルドの前提とWindowsの実行ファイル](docs/usage.md#ビルドと最初のアーカイブ)

```sh
cargo build --release --locked -p aiarc-cli

./target/release/aiarc list fixtures/basic-0.1.aiarc
./target/release/aiarc read fixtures/basic-0.1.aiarc --path docs/a.txt --offset 0 --length 6
./target/release/aiarc verify fixtures/basic-0.1.aiarc --full
```

一覧に `docs/a.txt` が表示され、`read` は末尾の改行を含む `hello\n` の6バイトを標準出力に返します。自分のファイルを圧縮・展開する例も用意しています。[作成・読み取り・展開の手順](docs/usage.md#ビルドと最初のアーカイブ)

## macOSアプリとFinder

Apple Silicon Macでは、XcodeとRustを用意して `./script/build_and_run.sh` を実行すると、アプリをビルドして起動できます。FinderのQuick Lookと圧縮メニューを使うには、生成したアプリと同梱拡張をmacOSに登録します。[ビルドと登録の手順](docs/phase2.md)・[アプリで検索とプレビュー](docs/phase2.md#アプリで検索とプレビュー)・[プレビューの対応形式](docs/quick-look-media.md)・[Finderの圧縮メニュー](docs/phase5-finder-service.md)

ビルド25以降の初期設定は英語です。**⌘＋,** で **Settings** を開き、**Language → 日本語** を選ぶと、表示を日本語に切り替えられます。選んだ言語は次回の起動時にも使われます。

![Intelligent Archiveの「プレビューのみ」でBasicアーカイブ内の生成建築写真を表示している画面](docs/assets/readme/macos-image-preview.webp)

Finderでも、同じアーカイブをスペースキーで開き、一覧から画像をプレビューできます。

![FinderのQuick Lookでアーカイブ内のファイル一覧と原本画像のプレビューを表示している画面](docs/assets/readme/macos-quick-look.webp)

## ローカルAIとMCP

macOSのローカルAI版では、既存のBasicを開いて **ローカルAI** から質問できます。モデルはMac内で動き、回答には参照した原本のパスとバイト範囲が表示されます。[ローカル版の起動方法](docs/macos-local-ai.md)・[アプリの導入とローカルAIの初回設定](docs/macos-local-ai-setup.md)

![macOSアプリのローカルAI画面。回答と、根拠の原本パス・バイト範囲が表示されている](docs/assets/readme/macos-local-ai.jpg)

他のMCPクライアントからも、対象アーカイブを明示して読み取り専用サーバーを使えます。[MCPの手動設定](docs/desktop-ai-setup.ja.md#手動設定に使うmcpコマンドを用意する)・[CLI検索と索引の手順](docs/usage.md#ai用コンテキスト全文検索mcp)

## 対応環境

| 入口 | 主な用途 |
| --- | --- |
| CLI | macOS・Linux・Windowsでの作成、一覧、部分読み取り、展開、検証。[利用ガイド](docs/usage.md#ビルドと最初のアーカイブ) |
| macOSアプリ | Apple Siliconでの作成・展開、パス検索、画像・動画・テキスト・PDFのプレビュー、Finder連携、対応モデルを使ったローカルAI検索。[macOSの使い方](docs/phase2.md)・[ローカルAIの使い方](docs/macos-local-ai.md) |
| Windowsビューアー | x64での読み取り専用の一覧・格納済みプレビュー。[ビルドと実機検証](docs/phase4-windows-viewer.md) |
| Python SDK・Rust | アプリやスクリプトへの読み取り・検索機能の組み込み。[Python SDK](docs/usage.md#python-sdk)・[Rust Coreの設計](docs/architecture.md) |
| Web Reader | ブラウザ内で一覧、指定バイト範囲、整合性を確認するWasm検証版。[起動とブラウザ検証](docs/phase4-web-reader.md) |

## 形式と検証

Basicは通常ファイルとディレクトリを保存します。Previewは画像・テキストのプレビューを追加し、Intelligenceは検索用の派生データを格納できます。世代管理や暗号化には専用CLIコマンドがあります。通常ファイルのバイト列と相対パスを保存し、ACL・拡張属性などの対応範囲は利用ガイドに記載しています。[形式仕様](spec/format-0.1.md)・[保存対象と制約](docs/usage.md#データを預ける前に)

約1 GiBの非反復合成データで、一覧取得時の原本データ読み込みは **0 B** でした。Apple M3 Max・APFS上で、準備後に実MCPクライアントから25回測った **64 KiBの原本取得はp95で0.469 ms** でした。初回の取得では対象の2チャンク・155,338 Bを読みました。[測定条件と結果](docs/ai-direct-access.md#性能)

[詳細な利用ガイド](docs/usage.md) · [安全性と検証](docs/security.md) · [macOSビルド27とソースの対応](docs/source-provenance.md) · [開発仕様書](DEVELOPMENT_SPEC.md) · [設計判断](docs/adr/)

## ライセンス

Intelligent Archiveの自作コードにはMITライセンスを適用します。macOS・Linux・Windowsの配布物には、それぞれの依存ライブラリのライセンス表示を収録しています。[MITライセンス本文](LICENSE)
