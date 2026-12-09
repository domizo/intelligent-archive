# Phase 4　HTTP Rangeによる部分読み込みと検索

2026-12-08 JST、仕様書§11.1–11.2の実装とローカル検証を完了した。CLIの `remote` にHTTPS URLを指定して、概要、一覧、原本範囲、ファイル全体のストリーム、構造・全件検証、索引検索を実行できる。ファイルパスを取る従来のCLIと同じReaderを使用する。[実行例](usage.md#http-rangeでの一覧部分読み込み検索)・[設計判断](adr/0011-http-range-reader.md)

## 転送量と要求回数

macOS 26.6.2 arm64で合成アーカイブ8,443,859 Bを使用した。各操作を空のキャッシュから5回実行し、HTTPサーバーが返した範囲、CLIの統計、ローカルReaderの応答を照合した。概要・一覧・構造検証・部分取得2種・属性検索・日英の全文検索の40試行がすべて成功した。

| 操作 | 要求数 | 転送した本文 | 転送した原本DATA | 全体GET比の転送量削減 |
|---|---:|---:|---:|---:|
| 一覧 | 8 | 6,020 B | 0 B | 99.93% |
| ファイル名検索 | 10 | 6,022 B | 0 B | 99.93% |
| 日本語原本の9 B取得 | 10 | 6,073 B | 52 B | 99.93% |
| 英語または日本語の全文検索 | 各13 | 各55,176 B | 各0 B | 各99.35% |

全文検索ではSQLite索引49,152 Bを取得した。属性検索では索引の取得も0 Bだった。連続384 KiBの部分読み込みでは対象3チャンクを1回のRange要求にまとめ、取得結果が原本と一致した。要求数には版を確かめるためのGETも含む。[全操作の遅延・キャッシュヒット・失敗率](../benchmarks/phase4.md)・[各試行の測定値](../benchmarks/results/phase4.json)

## 変更検知と通信の安全性

- Rangeを無視する200、ETagや全長の変化、応答区間やエンコーディングの不一致、転送予算の超過など、16条件が期待どおり停止した。原本チャンクまたはSQLiteの取得直後に版が変わる試験でも、部分取得・検索ともに標準出力は空だった。
- HEADを提供しないサーバーで正常に開けた。一時的な503の後は同じ範囲を同じETagで1回再試行して成功した。ファイル全体を求めたストリームと明示的な全件検証も成功した。全ファイルのストリーム出力は逐次処理であり、途中で失敗すると検証済みの先頭部分が標準出力に残り得る。
- TLS試験では一時CAとサーバーを同じMacに用意した。通常のCLIは未信頼証明書を拒否し、HTTP要求は0件だった。専用テストプロセス内で一時CAを信頼した場合は、同じTLS接続先への条件付き範囲取得で期待どおりのバイトが返った。
- URLの署名パラメーターがエラーや統計に含まれないこと、既存の統計ファイルを上書きしないことを確認した。Basic CLIとMCPの通常依存ツリーには `aiarc-http`、reqwest、rustlsが入らない。

## 品質ゲートと再実行

macOSでfmt、既定・全featureのClippy、workspaceのreleaseビルドが成功した。Rustテストは既定構成51件、全feature構成52件が合格。TLSサーバーが必要なRustテスト1件は専用スクリプトから実行して合格した。既存のPhase 3 CLIとMCPの結合試験も成功した。2つのCargo.lockのRustSec監査、製品workspaceの依存元・ライセンス等の検査を実施した。[依存監査の内訳](security.md)

ローカルでの再実行にはRust、Python、OpenSSLを使用する。プロジェクトのルートで次を実行する。

```sh
cargo build --locked --offline --release --target-dir target/phase4 -p aiarc-cli --features remote,intelligence
python3 tests/phase4/range.py target/phase4/release/aiarc
python3 tests/phase4/tls.py target/phase4/release/aiarc
```

## 適用範囲と次の作業

測定対象はループバックHTTPとローカルTLS。実クラウドの署名付きURL、広域網の遅延、Windows・Linux上での今回のHTTP実装の動作は未検証。現実の転送時間はRTTと要求数にも左右される。今回の結果は転送本文の削減を実証した。

§11.1–11.2の計画は4/4件、§11.3のローカル計画は13/13件完了した。§11.3ではPython SDKとWindowsビューアーを実装し、WebAssembly ReaderとLanceとの往復をローカルで検証した。[Python SDK](phase4-python.md)・[Windowsビューアー](phase4-windows-viewer.md)・[Web Reader](phase4-web-reader.md)・[Lance連携](phase4-lance.md)
