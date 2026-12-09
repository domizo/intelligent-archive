# ADR 0014　ローカルFileを使うWasm Reader

2026-12-08採用。仕様書§11.3のWeb Readerを、ブラウザで利用者が選んだローカルファイルで検証する。ネイティブのWriter・展開処理・ファイルハンドルを利用するコードはUnixとWindowsのターゲットに限定した。フォーマット検証・チャンクのデコード・ハッシュ検証・Readerの公開一覧スキーマを共有する。[仕様書](../../DEVELOPMENT_SPEC.md)・[Core](../../crates/aiarc-core/src/lib.rs)

## ブラウザI/OとZstandard

従来のReaderは同期的な `ReadAt` を使う。ブラウザで選んだ `File` を専用Workerに渡し、`Blob.slice` と `FileReaderSync` でReaderが指定した区間だけを読み取る。オフセットはRust内でu64として計算し、ブラウザに渡す前にファイルの範囲を確認する。形式の最大長1 TiBはJavaScriptの整数を正確に表せる範囲内に入る。全件検証中も画面とWorkerを別に保ち、別ファイルを選んだときと90秒のタイムアウト時は画面側がWorkerを終了する。[Blob.slice](https://developer.mozilla.org/en-US/docs/Web/API/Blob/slice)・[FileReaderSync](https://developer.mozilla.org/en-US/docs/Web/API/FileReaderSync/readAsArrayBuffer)

Zstandardは既存の `zstd-sys` に含まれるWasm用のCライブラリ互換ヘッダーを使い、同じCデコーダーをWasmにリンクする。RAWとZstandardで既存のチャンク長・デコード窓・ダイジェスト検査を共有する。Wasmコードを含む静的ライブラリのシンボルを最終リンクで見つけられるよう、ビルドではWasm対応のClangと `llvm-ar` を指定する。ブラウザ結合とツールの依存は `bindings/web` の独立したロックファイルで管理する。[RustのWasmターゲット](https://doc.rust-lang.org/rustc/platform-support/wasm32-unknown-unknown.html)・[ブラウザ結合](../../bindings/web/Cargo.toml)

## 入力と上限

メタデータの格納長8 MiB、解析作業予算64 MiB、読み出し結果1 MiB、デコード済みのチャンクキャッシュ8 MiB、Wasm線形メモリ256 MiB。全件検証は格納長64 MiB以下かつ論理長256 MiB以下のファイルが対象。大きなアーカイブもメタデータと範囲が予算内なら一覧・部分読み込みができる。構造検証の結果は最初に開いた時点のもの。ブラウザの `File` と各読み出し時の検査を使うため、OS固有のファイル同一性照合はブラウザの振る舞いに依存する。画面にはパスと本文を文字列として設定する。[Wasmの上限とI/O実装](../../bindings/web/src/lib.rs)・[ブラウザでの実測](../phase4-web-reader.md)
