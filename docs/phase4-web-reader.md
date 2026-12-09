# Phase 4　Web Readerの技術検証

既存のRust `ArchiveReader`、Zstandard Cデコーダー、BLAKE3をWebAssemblyで動かした。検証画面ではローカルの `.aiarc` を選び、一覧・バイト範囲・整合性を確認できる。アーカイブは専用Workerで必要な箇所だけ読み込み、試験中のHTTP通信はループバックからの画面・JS・Wasm取得に限られた。[設計判断](adr/0014-browser-reader.md)・[画面とWorker](../apps/web)

## ビルドと起動

Rust 1.100.1、Wasmターゲット、Wasmを出力できるClang、`llvm-ar`、`wasm-bindgen-cli` 0.2.130を用意する。MacではApple Clang 21と、既存のLLVM-MinGWに同梱されている `llvm-ar` 23.1.7を使った。コンパイラをPATHに置くか、`CC_wasm32_unknown_unknown`、`AR_wasm32_unknown_unknown` で指定する。[ビルドスクリプト](../script/build_web_reader.sh)

```sh
rustup target add wasm32-unknown-unknown
cargo install wasm-bindgen-cli --version 0.2.130 --locked
./script/build_web_reader.sh
python3 -m http.server 8765 --bind 127.0.0.1 --directory target/phase4-web/dist
```

依存がキャッシュ済みなら `./script/build_web_reader.sh --offline` でビルドできる。ブラウザで [http://127.0.0.1:8765/](http://127.0.0.1:8765/) を開き、`fixtures/basic-0.1.aiarc` を選択する。たとえば `docs/a.txt` から開始位置1・長さ3を読むと `ell` が表示される。

オンライン配置用の静的資産は `tar -czf target/phase4-web/web-reader.tar.gz -C target/phase4-web/dist .` でまとめられる。承認後に静的ホストの同じディレクトリーに展開し、`.wasm` を `application/wasm` で配信する。今回の配信先はローカルのループバックのみ。

## ブラウザでの実測

2026-12-08 JST、macOS 26.6.2 arm64。Codex内蔵ブラウザでファイル選択から日本語の表示まで操作し、Chromium 151.0.7922.34で自動試験 **13/13件合格**。1360×920と390×844で画面を確認した。自動試験ではコンソール警告・エラーは0件で、アーカイブのHTTP送信は観測されなかった。[ブラウザ自動試験](../tests/phase4/web_reader.mjs)

| 操作 | 取得した原本 | Fileから実際に読み込んだ範囲 | うちDATA |
|---|---:|---:|---:|
| 8,394,945 Bの混在試料を開く | — | 6,041 B / 4回 | 0 B |
| 一覧の2ページ | — | 0 B | 0 B |
| RAWの一部分 | 4,096 B | 88,856 B / 1回 | 88,856 B |
| Zstandardの一部分 | 96 B | 74 B / 1回 | 74 B |
| 同じRAW範囲を再取得 | 4,096 B | 0 B | 0 B |
| 8 GiBの疎アーカイブを開く | — | 485,054 B / 4回 | 0 B |
| 疎アーカイブ内の6 GiB以降を読む | 16 B | 1,046,431 B / 1回 | 1,046,431 B |

読み込み量はWorkerが `Blob.slice` で取得した長さで、OSのストレージ実測とは区別する。部分読み込みでも、一部だけが必要な場合に対象チャンクを検証するため、チャンク全体を取得する。8,394,945 Bの混在試料にはRAW 100チャンク、Zstandard 4チャンクが入り、取得した範囲はネイティブCLIと合成原本に一致した。Zstandardの実行時間は端末やキャッシュに依存するため、この検証では性能目標を設定していない。

仕様上許容されるPreview固定ベクトルも開いて、原本取得と完全検証に成功した。範囲外、読み出し上限超過、無効なヘッダー、DATA破損は該当する経路で拒否された。8 GiB試料の全件検証は対応サイズを超えるため、追加読み込み0 Bで拒否された。Wasmは534,280 B（`gzip -n` で206,636 B）。

## 品質・再実行

macOSのRust workspaceでfmt、全featureのClippy、releaseビルドに成功し、既定構成51件が合格した。ローカルTLSを個別起動して実行するHTTPテスト1件は今回の対象外。Wasm用の独立workspaceもfmt・Clippyとreleaseビルドに成功した。Web用のCargo.lockの90依存を手元のRustSecデータベース1,627件と照合し、警告は0件だった。

ブラウザ検証にはPlaywrightを使用する。開発用の端末にあるPlaywrightとChromiumを使うか、既存の検証用環境を用意する。標準のモジュール解決で利用できない場合は `PLAYWRIGHT_MODULE` にPlaywrightの `index.mjs` のパスを指定できる。

```sh
cargo build --workspace --release --locked
python3 tests/phase4/web_fixture.py target/release/aiarc target/phase4-web/test-fixtures
node tests/phase4/web_reader.mjs http://127.0.0.1:8765/ target/phase4-web/test-fixtures target/phase4-web/browser-report
```

大容量試験を含めるときは、[Phase 2で使った8 GiB試料の生成手順](phase2.md#ビルド配置再検証)に従い、末尾の引数に試料パスを追加する。測定値、画面、Rustの検証ログを保存した。証跡ZIPのSHA-256は `c4b3d089d9d0a63e20cdca465a6bf4b71f2158f07f33290d26650aaea5c3e04b`。

今回の実装範囲はローカルの読み取り専用Reader。追加のWebKit試行は手元にある旧WebKitとPlaywright間のプロトコル不一致でページを開く前に終了した。Safari・Firefox・スマートフォン実機は未検証。リモートURL、索引検索、書き込み、エクスポートは今後の検討範囲。
