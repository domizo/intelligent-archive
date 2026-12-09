# macOSアプリでBasicアーカイブに質問する

DMGから起動する場合の実行環境とモデル選択方法を、別ページにまとめた。[配布候補の初回設定](macos-local-ai-setup.md)

Apple Silicon MacのローカルAI版を、リポジトリのルートでビルドして起動する。

```sh
./script/build_and_run.sh --local-ai fixtures/basic-0.1.aiarc
```

このコマンドは `target/macos/local-ai` にアプリを作成する。引数のファイルを省略した場合は、起動後に **⌘O** で手元のBasicアーカイブを開く。アーカイブ画面の **ローカルAI** を押し、質問を入力して **質問する** を押す。回答の下に、参照した原本の内部パスとバイト範囲が表示される。`[0, 6)` は先頭から6バイトを表し、位置6を含まない。

ファイルを探すときは名前や拡張子を指定する。本文中の言葉を探すときは、検索対象のフォルダか拡張子を質問に含める。実行中は **停止** で中断できる。シートを閉じたり開くアーカイブを変更したりした場合も、問い合わせの接続を閉じる。

ローカル版では、インストール済みのChatGPT.app同梱のCodex CLI、HomebrewなどのPython 3.10以降と `llama-server`、LM Studioの既定の場所にある `gpt-oss-20b-MXFP4.gguf` を使う。モデルはコマンドによるダウンロードを必要としない。ビルドのみの場合は `--build-local-ai` を使う。[CLI版の前提と起動手順](codex-local-usage.md)

## アプリと原本の扱い

GUIは既存のmacOS App Sandboxで動作する。組み込みXPCサービスがこのビルドのアプリからの接続を確認し、開いている1件のBasicを読み取り専用MCPに渡す。Codexと推論サーバーの通信はMac内のループバックに限定される。原本のパス・範囲には、読み取りに成功したMCPの応答を使う。回答はモデルの文章として別欄に表示する。[AppleのProcessの説明](https://developer.apple.com/documentation/foundation/process?changes=_8)・[設計判断](adr/0041-macos-local-ai.md)

## このMacでの検証結果

2026-12-09。macOS 26.6.2でローカル版を起動し、既存の `basic-0.1.aiarc` を開いた。「ローカルAI」のシートから日本語で `.txt` のファイル名検索と原本の確認を依頼した。回答欄に `hello`、原本欄に `docs/a.txt` と `[0, 6)` が表示された。CLIで同じ範囲を読んだ結果は `hello\n` で、アーカイブのSHA-256は既存の固定値と一致した。

アプリと組み込みXPCのアドホック署名をローカルで検証した。通常版とローカルAI版のアプリでApp Sandboxを確認した。Pythonの中継・出典抽出テスト9件、Swiftランナー試験6件、Finder・Quick Look・アプリモデルの既存検証も合格した。[機械可読の証跡](../benchmarks/results/ai-direct-macos-app.json)
