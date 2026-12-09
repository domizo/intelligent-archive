# Phase 5　時刻付き動画検索の技術検証

macOSで、クエリ画像に似た場面をアーカイブ内のH.264動画から探す `phase5_video_search` を追加した。AVFoundationで動画の先頭から1秒間隔のフレームを取り、既存のVision FeaturePrintで距離を計算する。距離の小さい順に最大5フレームを返す。結果にはAVFoundationへ要求した時刻、実際に取得したフレームの時刻、動画原本のファイルID・パス・BLAKE3・バイト範囲が入る。[設計判断](adr/0021-video-frame-search.md)・[試作コード](../crates/aiarc-intelligence/examples/phase5_video_search.rs)

## 検索と原本照合

2026-12-08、macOS 26.6.2 arm64、Rust 1.100.1。ネットワークを禁止した環境で、FFmpeg 9.1で生成した6秒のH.264動画2本（MP4とMOV）を検証した。合成動画は4 fpsで、2秒ずつ計6場面、5種類の被写体を含む。別に描画した15枚をクエリに使い、検索結果の実時刻が正しい種類の場面の半開区間に含まれる場合を正解とした。[コーパス生成](../experiments/video_search_corpus.py)・[実測JSON](../benchmarks/results/phase5-video-search.json)

| 順位付け | 1位が正しい場面 | 上位3フレームに正しい場面を含む |
|---|---:|---:|
| Vision FeaturePrint | 15/15 | 15/15 |
| アーカイブ順・時刻順 | 3/15 | 6/15 |

両動画の原本を完全検証・照合し、検索結果75行のファイルID・ダイジェスト・バイト範囲を確認した。ヒットに含まれた12組の動画・時刻を、ffprobeが独立して列挙した元のフレーム時刻と照合した。原本2本を検索結果のバイト範囲から取り出して元のバイト列と照合し、検索前後のアーカイブのSHA-256が一致した。

別の4 fps試料では375 msを要求したときに250 msのフレームが返った。時刻の許容差をゼロに設定していても、要求時刻と実時刻が異なる場合がある。いずれもフレーム時刻としてミリ秒単位で記録し、原本再生時の参照には `actual_ms` を使う。[Appleの時刻許容差の説明](https://developer.apple.com/documentation/AVFoundation/AVAssetImageGenerator/requestedTimeToleranceBefore)

今回の1実行では、2本の動画を開いて12フレームを索引化するまで292.77 ms、クエリ画像1枚の読み込み・特徴量生成・照合の中央値は5.35 ms、p95は8.67 msだった。プロセス起動を含む15クエリ一括は698.16 msだった。実際の動画での検索精度と所要時間は未評価。1秒間隔より短い場面はサンプリングで見落とす可能性がある。

## 入力制限と回帰

- 選択対象はファイル種別ボックスを持つMP4・MOV。映像トラックは自己完結したH.264の1本に限定する。各辺1,920 px、総画素数1,920×1,080、長さ30秒、1ファイル16 MiBを上限とし、特徴量を作る画像は長辺512 px以下にする。最大候補8本、原本読込合計64 MiB、サンプル予算120枚。
- Coreで検証した原本は新しい専用一時ディレクトリーへ置き、外部参照を禁止したAVFoundationで読み取る。メタデータの取得および1フレームの生成はそれぞれ5秒で打ち切り、全体は処理の節目で60秒の経過を確認する。通常終了と検出した失敗では一時ファイルを削除する。
- 非H.264、映像トラック複数、寸法・時間・ファイル容量超過、破損動画、不正な参照時刻を拒否した。異常な候補が混在しても正常候補は検索できた。壊れたアーカイブや不正なクエリはエラーを返し、部分的な結果を出力しなかった。
- 前回の画像から画像を探す試作は再び1位15/15件。文章から画像を探す試作はハイブリッドで1位8/15件、上位3件10/15件だった。Rustの標準61件、全feature 62件と順位付けの単体試験2件は合格。個別起動用のHTTP TLS試験1件は除外した。fmt、Clippy、releaseビルド、Windows x64ターゲットの型検査も合格した。動画の実行確認はmacOSで行った。

後続作業で、WAVの英語発話を時刻付きで全文検索する試作、OBJの3D形状検索、PSDの表示レイヤー名検索を検証した。音声の意味検索、他の映像コーデック、動画内の全フレームを使った検索は今後の対象。[音声内の発話検索](phase5-audio-search.md)・[3D形状検索](phase5-mesh-search.md)・[PSDレイヤー名検索](phase5-psd-search.md)

## 再実行

macOS 14以降、macOS SDK、H.264エンコーダー `libx264` を持つFFmpegとffprobeを使う。試作のフレーム生成にはOSのAVFoundationを使い、FFmpegは合成コーパスの生成と独立した時刻照合に使う。

```sh
cargo build --release --locked --offline -p aiarc-cli
cargo build --release --locked --offline -p aiarc-intelligence \
  --features video-search-probe --example phase5_video_search
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' \
  python3 -B tests/phase5/video_search.py target/release/aiarc \
  target/release/examples/phase5_video_search --json target/phase5-video-results.json
```

既存のローカルアーカイブを検索する場合は `target/release/examples/phase5_video_search ARCHIVE QUERY_IMAGE [QUERY_IMAGE ...]` を使う。

原本アーカイブ、検索結果、静止画の回帰、実時刻のネイティブ試験を保存した。証跡ZIPのSHA-256は `e2dbc130fd86ab86e7dc2ce15ace66e34022b39f185ec261e4dd3db12fbc06c0`。
