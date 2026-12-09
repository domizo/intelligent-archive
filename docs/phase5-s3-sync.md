# Phase 5　S3差分同期のローカル技術検証

`experiments.s3_sync` はS3互換のループバックサービスに対し、Basic 0.1またはSnapshot 0.2の指定世代を同期する試作。各オブジェクトとマニフェストを格納した後に条件付きPUTで `HEAD` を確定する。現在または過去の確定リビジョンを、旧版CLIで読める単一のBasic 0.1へ復元して原本を照合する。[設計判断](adr/0031-loopback-s3-sync.md)

## 検証結果

2026-12-08にmacOS 26.6.2 arm64のループバック上で、Moto 5.2.7、Boto3・Botocore 1.44.19、Rust 1.100.1を使って実測した。合成3 MiB試料の初版・新版、Snapshotの第1世代を取得し、元のBasicと全バイト一致した。旧版CLIでの完全検証にも合格した。[実測JSON](../benchmarks/results/phase5-s3-sync.json)

| 更新時に送受信した主なデータ | サイズ |
|---|---:|
| 新版Basic全体 | 3,181,437 B |
| 新規オブジェクト4個のアップロード | 37,311 B |
| 既存42個の内容照合のためのダウンロード | 3,145,838 B |
| 親マニフェストの取得 | 1,676 B |

新版全体に比べ、アップロード量は98.83%減った。試作は再利用時に内容を読み戻すため、この試料では上記3項目の送受信合計が3,184,825 Bとなった。`HEAD` とHTTPヘッダーを含まない比較なので、総通信量の改善は確認していない。Motoでは今回指定したSHA-256チェックサムが不正なPUTも受理されたため、試作はチェックサムの応答だけで再利用を決めず、バイト列を取得して照合した。

## 競合・通信中断・異常系

- 2件の更新が同じETagを取得し、データの準備を終えた後、条件付きPUTを順に送った。1件が確定し、もう1件はHTTP 412で拒否された。空ストア用の条件付きPUTを既存のHEADに送る試験もHTTP 412だった。エミュレーターの別の並行HTTP試験では、12回すべてで一方が200、もう一方が412だった。
- 実際のHTTP接続を切断する試験を行った。確定要求をサービスに渡す前に切断した場合は状態不明を返し、再試行の新規アップロードは0 Bだった。サービスのHTTP 200応答をクライアントへ返す前に切断した場合は、HEADを読み直して成功を判定した。どちらの試験も取得したBasicが元ファイルと一致した。
- 未確定のマニフェスト、欠落・破損したオブジェクト、ダウンロード上限、既存の出力パスなど9件を拒否した。接続先の指定は `http://127.0.0.1:<port>` に絞り、外部ホスト、認証情報を含むURL、追加パスを拒否した。
- 試作CLIの起動と復元、Python依存の整合性、Rustのfmt・Clippy・リリースビルドが合格した。Rustの既定テストは61件が合格し、独立起動用のHTTP TLSテスト1件は除外した。

Cloudflare R2の専用非公開バケットでは、後続の試験で条件付き更新、再試行と復元、および単一PUTのCRC64/NVMEの照合を確認した。AWS S3実サービス、AWS IAM、チェックサムによる再利用照合の通信量削減は未検証。[R2実サービス検証](phase5-r2-sync.md)

## 再実行

既存のS3互換サーバーをループバックで起動する。今回のMoto起動スクリプトと、使用したPython依存のバージョン・ハッシュは証跡ZIPに含めた。Rust CLIをビルドし、`IA_PYTHON` に検証用Python、`IA_S3_ENDPOINT` にループバックの接続先、`LEGACY_AIARC` に旧版CLIを指定する。統合試験は専用の合成データ用バケットを作成する。

```sh
cargo build --workspace --release --locked --offline
"$IA_PYTHON" -B tests/phase5/s3_sync.py target/release/aiarc \
  --endpoint "$IA_S3_ENDPOINT" --previous-cli "$LEGACY_AIARC" \
  --json target/phase5-s3-sync-results.json
```

試作コマンドを直接使う場合は、使い捨てのテスト用バケット `aiarc-demo` とBasicファイルを用意する。

```sh
"$IA_PYTHON" -m experiments.s3_sync --cli target/release/aiarc \
  --endpoint "$IA_S3_ENDPOINT" --bucket aiarc-demo --prefix example \
  push sample.aiarc --expect none
"$IA_PYTHON" -m experiments.s3_sync --cli target/release/aiarc \
  --endpoint "$IA_S3_ENDPOINT" --bucket aiarc-demo --prefix example \
  pull --output restored.aiarc
```

試験結果、ローカル環境の記録、HTTP切断と条件操作の再検証スクリプトを収録した。ZIPのSHA-256は `a11eef64b594d66dac6c33d50b0ac71a06657afeb591aabb070c57fe880950f9`。
