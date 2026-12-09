# Phase 5　文章からの画像検索の技術検証

macOSで、英語の文章からアーカイブ内のPNG・JPEGを探す試作 `phase5_text_image_search` を追加した。Visionの画像分類 revision 2でラベルを生成し、語句一致または既存の `apple-word-en` を併用するハイブリッドで上位5件を返す。判定に使ったラベル、分類信頼度と一致スコアに加え、ファイルID・BLAKE3・原本のバイト範囲を返す。スコアはラベルを介した順位付けに使う。対象画像の原本は既存Coreが検証する。[設計判断](adr/0020-text-retrieval-over-image-labels.md)・[試作コード](../crates/aiarc-intelligence/examples/phase5_text_image_search.rs)

## 実測結果

2026-12-08、macOS 26.6.2 arm64、Rust 1.100.1。外部通信を禁止し、既存の合成コーパスの5種類・画像16枚で、名前を指定する英語5件と言い換え・描写10件を検索した。同じ種類の画像が指定順位内にあることを正解とした。アーカイブ順の結果も同じクエリで採点した。[評価スクリプト](../tests/phase5/text_image_search.py)・[実測JSON](../benchmarks/results/phase5-text-image-search.json)

| 順位付け | 正解が1位 | 正解が上位3件 | 結果が1件以上 |
|---|---:|---:|---:|
| 語句一致 | 1/15 | 1/15 | 1/15 |
| ハイブリッド | 8/15 | 10/15 | 14/15 |
| アーカイブ順 | 3/15 | 9/15 | 15/15 |

ハイブリッドの言い換え・描写では6/10件が1位に一致した。帆船では「帆を使って水上を進む船」に相当する描写から `boat` が選ばれた。一方、ビル群の3クエリはすべて1位を外した。合成画像の山や花に `pyramid` や `origami` が付く例もあり、分類ラベルの語彙と正確さが検索結果に影響した。実際の写真・日本語・画像と文章の共通Embedding方式は未評価。

ハイブリッドの1回の実行では、アーカイブを開いて16画像の分類とラベルのベクトル化を終えるまで312.24 ms、1クエリの中央値は0.063 ms、p95は0.402 msだった。語句一致の索引作成は257.84 ms。クエリ時間は前処理と順位付けを含み、CLI起動や索引作成を除く。この小規模試料の単発実測であるため、方式間の処理時間差は再現性を評価していない。

## 原本の照合と回帰

- アーカイブの通常ファイル17件を完全検証し、全件のバイト列を原本と照合した。全検索結果のファイルID・ダイジェスト・範囲を確認し、重複を除く16パスを返された範囲から読み戻して原本と照合した。検索前後のアーカイブのSHA-256は一致した。
- 語彙にないクエリはハイブリッドでも語句一致へ切り替え、ヒット0件を返した。構造が壊れたアーカイブ、空の検索語、512 B超の検索語、33件の一括クエリを拒否した。壊れたPNGと4 MiB超のファイルを含む試料では、正常な画像だけを索引に入れた。
- 前回の画像から画像を探す試作は15/15件で1位が一致し、原本照合と異常系も再び合格した。共有したデコーダーで静止PNG/JPEGを処理し、APNG・切断PNG・寸法上限超過を拒否した。Rustは既定61件、全feature 62件、順位付けの単体試験2件が合格した。個別起動用のHTTP TLS試験1件は除外した。fmt、Clippy、releaseビルド、Windows x64ターゲットの型検査は成功し、実行試験はmacOSで行った。

## 再実行

macOS 14以降とmacOS SDKを使う。リポジトリのルートで次を実行する。

```sh
cargo build --release --locked --offline -p aiarc-cli
cargo build --release --locked --offline -p aiarc-intelligence \
  --features image-search-probe --example phase5_text_image_search
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' \
  python3 -B tests/phase5/text_image_search.py target/release/aiarc \
  target/release/examples/phase5_text_image_search --json target/phase5-text-image-results.json
```

既存の試験用アーカイブを検索する場合は `target/release/examples/phase5_text_image_search ARCHIVE --mode hybrid "a vessel with sails on the water"` を使う。語句一致を使う場合は `--mode lexical` を指定する。

評価JSON、合成アーカイブ、前回の画像検索の回帰結果と型検査のログを保存した。証跡ZIPのSHA-256は `b76f9413933fae73b1c8919fa5aadd36eedfa906cf0864306b1927d8af37cde8`。
