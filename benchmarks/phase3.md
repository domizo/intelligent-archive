# Phase 3　索引・検索・ベクトルのローカル測定

2026-12-08、Apple M3 Max、macOS 26.6.2 arm64、APFS、Rust releaseで実行した。固定seed 310031から英語Markdown 384件、日本語テキスト192件の計576ファイル（52,879 B）を合成した。用途を再現するための小規模な語彙と定型文であり、大規模索引の性能・自然言語理解・一般的な検索品質を評価するコーパスではない。[全試行の生データ](results/phase3.json)・[入力生成器](phase3.py)・[ネイティブ測定器](../crates/aiarc-intelligence/examples/phase3_probe.rs)

## 形式別の容量と作成時間

同じ入力で各プロファイルを3回生成した。下表は各操作の中央値。BasicとPreviewは同じ `pack_with_progress` のローカルZstd balanced設定。Intelligenceは各試行のBasicから生成し、「入力から」の列にその試行のBasic作成時間も加えた。索引化はステージングへのコピー・再生成・公開前のfull検証までを含む。右端は完成後に別途行ったfull検証の時間。全12アーカイブでさらに全576ファイルのバイト列を入力と比較し一致した。

| プロファイル | .aiarc格納長 | 入力から | Basicからの索引化のみ | 完成後full検証 |
|---|---:|---:|---:|---:|
| Basic | 114,901 B | 34.08 ms | — | 1.62 ms |
| Preview | 141,454 B | 29.96 ms | — | 1.81 ms |
| Intelligence（FTS） | 426,261 B | 59.33 ms | 21.31 ms | 1.83 ms |
| Intelligence（FTS＋ベクトル） | 889,109 B | 119.71 ms | 85.84 ms | 1.94 ms |

SQLiteセクションはFTSのみ311,296 B、ベクトルあり774,144 B。SQLiteイメージの構築はそれぞれ4.88 ms、70.84 ms。入力の圧縮・格納と索引付けは個別に選択できる。この小さいコーパスではアーカイブと索引のメタデータが原本の容量を上回った。3回ともBasicを先に作り、OSキャッシュは維持した。PreviewとBasicの時間差は実行順の影響を含む。

## 製品の検索経路

同一の開いたReader・SearchIndexで各クエリを1回ウォームアップし、各9試行の中央値を求めた。全クエリで要求 (k=10)、実際に返った結果も10件。結果・出典オブジェクトを組み立てるRust APIまでの時間で、CLI起動・MCP転送・JSON直列化は含まない。ベクトル付き索引のロード・照合・メモリ内FTS構築は別測定で3.55 msだった。

| クエリ | 実行経路 | 中央値 | 仕様目標 |
|---|---|---:|---:|
| `report-` | metadata | 0.0042 ms | 100 ms |
| `migration` | fts5_unicode61 | 0.0444 ms | 300 ms |
| `天体観測` | fts5_trigram | 0.0422 ms | 300 ms |
| `観測` | short_literal（2文字） | 0.0105 ms | — |
| `coastal wildlife migration` | semantic_exact | 0.0925 ms | 1,000 ms |
| `migration` | fts5_unicode61 + semantic_exact + RRF | 0.1312 ms | — |

意味検索はAppleのローカル英単語モデル `apple-word-en` revision 1、300次元、L2正規化したFloat32とコサイン類似度。全576セグメントのうち語彙に該当した384件をベクトル化した。日本語192件もFTSの対象となった。システムに存在するモデルを8.37 msで開き、初回のクエリEmbeddingは0.556 ms、別の48クエリでのwarmなEmbedding中央値は0.0260 ms。意味検索の行はクエリEmbeddingも含む。各目標はこの固定条件で達成した。

## 日本語トークナイザー比較

同じ日本語192件に対して、SQLite 3.51.0のFTS5 trigramと、macOSのNLTokenizer（日本語・単語単位）で事前分割してunicode61に渡す方式を比較した。原本文字列の完全な部分一致を参照集合と定め、6つの同一クエリで抽出した。製品の短いクエリはセグメント数・本文量に上限があるliteral経路を使う。表のtrigram列はこの補助手段を加える前のFTS5単体の結果。[SQLite FTS5](https://www.sqlite.org/fts5.html)・[Apple NLTokenizer](https://developer.apple.com/documentation/naturallanguage/nltokenizer)・[比較コード](phase3_tokenize.swift)

| クエリ | 原文一致件数 | trigram | NLTokenizer＋unicode61 |
|---|---:|---:|---:|
| 天体観測 | 64 | 64 | 64 |
| 観測 | 160 | 0 | 160 |
| 夜間測量 | 32 | 32 | 32 |
| 空観測 | 32 | 32 | 0 |
| 試料 | 32 | 0 | 32 |
| 生態系 | 32 | 32 | 32 |

`空観測` は `星空観測会` に含まれる語境界をまたぐ部分文字列。誤陽性は両方式とも0件。FTS表構築はtrigram 1.06 ms・45,056 B、NLTokenizer＋unicode61は0.88 ms・36,864 Bで、後者は事前の本文＋クエリ分割に別途5.89 msかかった。部分一致を提供し、macOS以外でも同じ索引を検索できるよう、製品はtrigramと短語のliteral検索を組み合わせている。

## ベクトル表現とANNの比較

同じ製品モデルから求めた384行×300次元のコーパスと、固定seedの別の英語4語クエリ48件を用いた。Float32の全候補内積・同点時は元の行順を正解としてRecall@10を算出。F16／I8は格納側を量子化し、入力クエリはFloat32を維持する。I8には各行のscaleを4 B加える。USearch 2.26.6はコサイン、HNSW connectivity=16、追加時64、検索時32、シングルスレッド。各クエリ1回のウォームアップ後に48件×5周測定した。容量はexactで配列の実バイト数、HNSWで保存したインデックスの実長。構築時間には表現の変換またはグラフ構築を含み、Embedding計算とディスク同期を除く。[USearch 2.26.6のAPIと指標](https://pypi.org/project/usearch/2.26.6/)

| 方式 | Recall@10 | 格納量 | 構築 | warmクエリ中央値 |
|---|---:|---:|---:|---:|
| Exact Float32 | 1.0000 | 460,800 B | 0.040 ms | 0.0203 ms |
| Exact Float16 | 1.0000 | 230,400 B | 0.020 ms | 0.0273 ms |
| Exact Int8 | 0.9875 | 116,736 B | 0.121 ms | 0.0592 ms |
| USearch HNSW Float32 | 0.9938 | 517,772 B | 94.58 ms | 0.2032 ms |

この比較のexact側は同じPython/NumPy 2.5.5の計測器を使用した。製品の厳密検索の実測は前段のRust APIの表にある。384行ではANN検索の処理とグラフの追加容量が上回った。Float16のRecallはこの48クエリに限った一致率で、製品は互換性のあるFloat32を採用する。

## 再実行

Apple Silicon Macに上記の英語システムモデルがある環境で、プロジェクトルートから実行する。NumPy・USearchはベンチマーク専用。SQLとベクトル比較はローカルで行い、モデルダウンロードやサービス契約を伴わない。最後の引数には未使用の出力先を指定する。

```sh
source .local-ia/env
cargo build --release --locked --offline -p aiarc-intelligence --example phase3_probe
uv venv --python 3.12 target/phase3/bench-venv
uv pip install --python target/phase3/bench-venv/bin/python --only-binary :all: numpy==2.5.5 usearch==2.26.6
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 \
  target/phase3/bench-venv/bin/python benchmarks/phase3.py target/phase3/new-run
```
