# ADR 0031　S3の条件付き書き込みで差分同期を検証する

2026-12-08採用。S3での同期契約を検証するため、ループバック専用のPython試作を用意する。実験では既存AWS SDKに認証ヘッダーとHTTP処理を任せ、既存のRust CLIでマニフェストの作成、原本の完全検証、新規ファイルへの公開を行う。同期ストアはv1を再利用し、不変オブジェクトのキーは内容のBLAKE3とする。[ローカル同期の設計](0029-local-delta-sync.md)・[ストア形式](../../spec/delta-sync-local.md)

不変オブジェクトと最初の `HEAD` には `If-None-Match: *` を指定する。既存 `HEAD` の更新では、読んだ値に付属するETagを `If-Match` に渡す。HTTP 409と412を競合として扱う。応答喪失時は `HEAD` を再取得し、今回作成したマニフェストが現在の `HEAD` と一致した場合に成功を確認する。現在値から確定を確認できない場合は状態不明を返し、条件なしの上書きや自動再試行を避ける。[Amazon S3の条件付き書き込み](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)・[Cloudflare R2の条件付き操作](https://developers.cloudflare.com/r2/api/s3/conditional-operations/)

試作では既存オブジェクトの長さとバイト列をGETで照合する。エミュレーターでチェックサム付きPUTが受理されても、そのサーバーがチェックサムの正しさを保証するとは限らない。再利用確認に必要な読み戻し量をアップロード量と別に集計する。配布形式への復元時には、HEADから到達できるマニフェストと必要なオブジェクトに限って取得する。オブジェクトは最大1 MiB、指定リビジョンまでの履歴取得は最大16 MiBに制限し、BLAKE3とRust CLIの完全検証を行う。[試験結果](../phase5-s3-sync.md)・[AWS SDKのPutObject](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/put_object.html)

実サービスの導入には、プロバイダーごとの条件付きPUT・チェックサムの保証、HTTPS、権限と監査の設計が必要になる。特にストレージ側で不変オブジェクトの上書きと削除を制約することで、クライアントによる内容照合からHEAD確定までの整合性を保つ。
