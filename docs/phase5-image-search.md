# Phase 5　ローカル画像類似検索の技術検証

§12.3とR16の画像を先行対象にした。macOSのApple Vision FeaturePrint revision 2で、クエリ画像に近いアーカイブ内のPNG・JPEGを最大5件返す。検索結果はファイルID、パス、原本BLAKE3、原本全体のバイト範囲、Visionの距離を持つ。距離が小さいほど近い。特徴量はコマンドの実行中だけメモリに置き、原本の読み取りには既存のCoreを使う。[設計判断](adr/0019-local-image-similarity.md)・[実装](../crates/aiarc-intelligence/examples/phase5_image_search.rs)

## 検索と原本照合の結果

2026-12-08、macOS 26.6.2 arm64、Rust 1.100.1。外部ネットワークを禁止した実行環境で768要素の特徴量を確認した。5種類の合成画像を使い、参照は15枚と完全重複1枚、クエリはバイト列の異なる15枚。クエリには独立した形状の違い、明るさ変更、部分遮蔽を含む。原本を判別する名称はアーカイブに入れず、合成時の分類ラベルは評価用マニフェストに置いた。[合成コーパス](../experiments/image_search_corpus.py)

| 順位付け | 1位が同じ種類 | 上位3件に同じ種類がある |
|---|---:|---:|
| Vision FeaturePrint | 15/15 | 15/15 |
| アーカイブ順 | 3/15 | 9/15 |

正解は同じ合成画像の種類であることとした。今回の1実行では、アーカイブを開いて16枚の特徴量を生成するまでが201.90 ms、クエリ1枚の読み込み・特徴生成・照合の中央値が6.53 ms、p95が11.35 msだった。プロセス起動を含む15クエリ一括は318.81 msだった。これらはこの合成試料での結果。一般の写真での検索精度は未評価。[計測JSON](../benchmarks/results/phase5-image-search.json)

通常ファイル17件をCoreで完全検証し、原本と全バイトを照合した。検索結果75行すべてのファイルID・パス・BLAKE3・locatorを照合し、重複を除く16件を返された範囲で読み戻して原本と照合した。完全重複2件は距離0でファイルID順に並んだ。検索前後のアーカイブはSHA-256が一致した。

## 入力制限と回帰

- 1件4 MiB・各辺2,048 pxまでの静止PNG/JPEGを採用する。長辺512 px以下に変換し、Vision revision 2で処理する。候補は正本の順で128件、原本読み込みは合計64 MiB、クエリは32枚まで。処理の節目で60秒の経過を検査する。Visionの個別呼び出しは途中で中断できない。
- 合成のPNG・JPEGで特徴量を生成し、1フレームのAPNG、終端が切れたPNG、2,049 pxの画像、4 MiBを超える画像を拒否した。壊れた画像と予算超過の候補を含むアーカイブでは対象外の件数を区別し、正常な候補を検索した。
- 壊れたクエリ画像・切断されたアーカイブ・33クエリはエラーとなり、結果JSONは出力されなかった。既存Rustテストは既定61件、全feature 62件が合格し、各構成で個別起動のHTTP TLS試験1件を除外した。fmt、Clippy、releaseビルド、Windows x64ターゲットでの型検査も成功した。画像検索の実行評価はmacOSで行った。

後続作業で、英語の分類ラベルを使う画像検索と、動画の時刻付きフレーム検索を試作した。音声・3D・PSD、特徴量の永続保存や別環境での互換性評価は残っている。[文章からの画像検索の結果](phase5-text-image-search.md)・[時刻付き動画検索の結果](phase5-video-search.md)

## 再実行

リポジトリのルートから実行する。macOS 14以降とmacOS SDKを使用する。

```sh
cargo build --release --locked --offline -p aiarc-cli
cargo build --release --locked --offline -p aiarc-intelligence \
  --features image-search-probe --example phase5_image_search
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' \
  python3 -B tests/phase5/image_search.py target/release/aiarc \
  target/release/examples/phase5_image_search --json target/phase5-image-results.json
```

手元の試験用アーカイブとクエリ画像を渡す場合は `target/release/examples/phase5_image_search ARCHIVE QUERY_IMAGE [QUERY_IMAGE ...]` を使う。

試験用アーカイブ、全クエリ結果、ネイティブ試験の入力とログを保存した。証跡ZIPのSHA-256は `4d2023df7bee9cc586aa67792a81434549eb07248d0ddc016378b639c2051f6f`。
