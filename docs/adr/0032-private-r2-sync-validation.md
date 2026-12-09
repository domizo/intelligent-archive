# ADR 0032　非公開のR2専用バケットで差分同期を検証する

2026-12-09採用。R14の実サービス検証では、差分同期ストアv1とRust CLIを再利用する。接続層をR2用に分け、Cloudflareアカウント固有の正規HTTPSエンドポイントと、検証専用に作成した `aiarc-r2-test-*` バケットの組み合わせに固定する。AWS SDKの署名とTLS検証を使い、別オリジンへの転送、別バケットの操作、プロキシ、意図しない自動再試行を拒否する。既存S3試作のループバック制限を維持する。[S3試作の設計](0031-loopback-s3-sync.md)・[CloudflareのBoto3接続例](https://developers.cloudflare.com/r2/examples/aws/boto3/)

最初の `HEAD` と各不変オブジェクトには `If-None-Match: *` を指定する。既存 `HEAD` は直前に観測したETagを `If-Match` に渡して更新する。PUTでは署名対象のSHA-256ペイロードとR2が対応する `Content-MD5` を送る。復元と既存オブジェクトの再利用可否は、BLAKE3識別子と上限付きの実データ照合で確認する。CRC64/NVMEへの対応は別の小さな試験で観測し、同期の成立条件から切り離す。[条件付き操作](https://developers.cloudflare.com/r2/api/s3/conditional-operations/)・[R2のS3互換性とチェックサム](https://developers.cloudflare.com/r2/api/s3/api/)

試験に使うのは合成データと新規の非公開バケットに限定する。一時認証は対象バケットのオブジェクト操作に限定し、管理と課金の操作はCloudflareダッシュボードで行う。実行後に検証用オブジェクトを削除し、バケットの消失とトークンの失効を確認する。結果には認証情報とアカウントIDを含めない。[R2のトークン権限](https://developers.cloudflare.com/r2/api/tokens/)
