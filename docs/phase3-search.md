# Phase 3　抽出・検索索引・根拠

検索オプション付きCLIは、開いたBasicまたはPreviewの原本から、新しいIntelligenceアーカイブを生成する。対象を内部パスで明示するか、全ファイルを選ぶ。ディレクトリを指定したときは、パス要素の境界でその配下を選択する。既存のReaderが展開・検証したバイト列を抽出器に渡す。基本Readerとパス検索にはSQLiteやモデルの初期化を要しない。[コンテナ仕様](../spec/ai-context.md)・[検索ライブラリ](../crates/aiarc-intelligence)

## 格納スキーマと失効

SQLiteのページサイズは4,096 B、読み書き形式はrollback journalの1。ビルドはインメモリDBのトランザクションで完結し、commit後に単一のDBイメージをシリアライズする。セクション全体は最大64 MiB。[SQLの正本](../crates/aiarc-intelligence/src/schema.sql)

| テーブル | 格納内容 |
|---|---|
| `index_info` | キー1の1行。抽出・分割・トークナイザ設定の世代文字列と正本METADATAのBLAKE3 |
| `documents` | 選択した通常ファイルのID、32 Bの原本BLAKE3、状態、検証済みUTF-8テキスト、任意の抽出型要約。格納するパスとサイズの正本はMETADATA |
| `word_search`, `gram_search` | FTS5 contentless表。本文の代わりに転置索引を持つ。rowidは全セグメントの1始まりの通番で、file ID・開始位置の昇順 |
| `vector_cache` | ローカルモデルを指定した場合の派生ベクトル1組。キー1、最大16 MiB。詳細は形式仕様のIAVEC001 |

読込時はセクション長と格納ハッシュ、SQLiteのページ数・形式、許可された全テーブル定義を照合する。外部DBは読み取り専用でメモリに開き、trusted schema・trigger・view・ATTACHを無効化する。原本digestを各ファイルに結び付け、抽出本文を再ハッシュして一致を検査する。登録された要約も正本に結び付いた抽出規則で再照合する。検索に用いる転置索引は、この検証済み本文からハンドルごとに1回だけローカルメモリに再生成する。受け取ったDBの仮想テーブルにMATCHを発行しない。この設計では、初回openに検証・構築のコストが掛かる。[SQLiteの防御設定](https://www.sqlite.org/security.html)・[SQLite FTS5](https://www.sqlite.org/fts5.html)

`ready`、`missing`、`not_loaded`、`stale`、`corrupt`、`limited`を区別する。元のMETADATA、原本digest、抽出器や分割設定の世代が違う場合は、派生情報の再構築が必要となる。ベクトルの状態は独立した `vector_status` で返す。ベクトルに失効・破損がある場合も、検証に成功した本文で全文検索できる。各検索ハンドルはMETADATAのdigestを保持し、別世代のReaderとの組み合わせを拒否する。

## 抽出と位置

UTF-8本文を扱う抽出器はMarkdown、JSON/JSONL、ソース、プレーンテキストの各形式名・バージョンを返す。JSONやコードも表示用のテキストとして読み、実行や構文再整形は行わない。PDF、Office、OCR、画像caption等には `unsupported` を記録する。無効なUTF-8・NULを含む入力は `failed`。本文や要約を作成できない場合も、元のアーカイブは保たれる。

セグメントは最大2,048 UTF-8バイト。後半に改行があればそこを境界とし、次は約256バイト手前から始める。すべての境界をUnicode scalarの境界に合わせる。空のテキストは空セグメント1件となる。IDは `seg-<file_id>-<先頭バイト>`。L2は明示的に要約を選んだ場合に限り、先頭最大384バイトを抽出する。L3、L4は原本先頭からの半開区間を返す。検索結果を短く表示するときも、実際に返すテキストに合わせて原本のオフセットを更新する。L5の範囲取得で同じバイトを照合できる。

| 予算 | 初期値 |
|---|---:|
| 選択パス数／選択した通常ファイル | 1,024／8,192 |
| 抽出入力 | 1ファイル256 KiB、合計4 MiB。無効なUTF-8の試行も加算 |
| 抽出時間 | 15秒。ファイル境界で確認し、予算外のファイルに `limited` を記録 |
| セグメント | 合計8,192。超過時はエラーとし、新規アーカイブを公開しない |
| 1クエリ・検索結果 | 256 UTF-8バイト、1〜50件、シリアライズした根拠の合計60 KiB |
| 属性検索・派生本文取得 | 1回最大50,000項目を走査、1回の本文取得最大64 KiB |
| SQLite | パース・値・スキーマ項目数の上限、期限付きprogress handler。FTS検索は2秒 |

## 検索経路とカバレッジ

- `metadata` は正本パスを大文字小文字を区別せず検索する。ディレクトリ要素単位のprefix、拡張子、原本サイズ範囲のフィルタを使える。
- `literal` は対象セグメントに対する大文字小文字を区別する文字列検索。許可するクエリ長は隣接セグメントの重複幅以下で、UTF-8境界をまたいで欠落しない。
- `fulltext` は英語等にFTS5 unicode61、日本語にFTS5 trigramを使う。日本語の3文字未満には短い文字列用の経路を使う。FTSにはパラメータ化した1つの引用フレーズを渡し、入力されたSQLやMATCH演算子を評価しない。BM25順位の同順位は通番で決定する。
- `semantic` は、登録されたモデル記述子が一致するときに正規化済みFloat32ベクトルを厳密検索する。 `hybrid` はFTS順位と意味順位のRRF（定数60）をセグメント単位で合成し、同順位は通番順にする。
- `auto` はパス・拡張子・空の条件をメタデータへ振り分ける。それ以外ではFTSを使い、モデルとベクトルが利用できればhybridを選ぶ。索引がない・古い・壊れた場合は属性検索に戻る。明示された検索方式の切り替えにはクライアントの許可を要する。

応答は経路、フィルタ、件数・応答予算、欠落の理由を含む。coverageには全通常ファイル数、選択・索引済み・未対応・失敗・予算外・除外の各件数を記録する。 `known=false` の場合に確定している項目は正本の通常ファイル総数のみ。索引外の全原本を暗黙に走査する処理はない。トークン数はシリアライズした根拠のUTF-8バイト数を3で割った参考推定値で、使用モデルのトークナイザが返した値ではない。[日本語・英語と原本位置の回帰試験](../crates/aiarc-intelligence/tests/search.rs)

## Intelligence Readerのファズ試験

`parse_intelligence` は全アーカイブのopen、オプション索引の読込、FTS検索、派生テキスト、ベクトルのデコードを通す。入力は64 KiBまで。SQLite単体の場合はBasic固定資料の正規のDirectory・Footerを生成してから読み込み、SQLite内部まで試行が到達するようにする。ベクトルは、既知の1セグメントに結び付いた2次元の合成正例を起点にデコードと再符号化を確認する。この試験はモデル資産を必要としない。fuzz crateの `intelligence` featureを外すと、従来のBasicパーサの依存関係を選べる。[ファズ対象](../fuzz/fuzz_targets/parse_intelligence.rs)・[合成ベクトル](../fuzz/seeds-intelligence/vector-1)

以下はプロジェクトのルートから実行する。SQLiteだけのシードは、独立生成したIntelligence固定ベクトルのオフセット185から49,152 Bを取り出す。

```sh
mkdir -p target/phase3/fuzz
corpus=$(mktemp -d "$PWD/target/phase3/fuzz/corpus.XXXXXX")
cp fixtures/basic-0.1.aiarc fixtures/intelligence-1.aiarc fuzz/seeds-intelligence/vector-1 "$corpus/"
dd if=fixtures/intelligence-1.aiarc of="$corpus/sqlite" bs=1 skip=185 count=49152 2>/dev/null
CARGO_NET_OFFLINE=true cargo +nightly fuzz run --features intelligence parse_intelligence "$corpus" -- -max_total_time=60 -max_len=65536 -rss_limit_mb=1024 -timeout=8 -seed=34027
cargo audit --no-fetch --db .local-ia/advisory-db --deny warnings --file fuzz/Cargo.lock
```

2026-12-08にmacOS arm64で上記4シード、AddressSanitizerで実行した。61秒間に1,700,281入力を処理し、終了コード0、クラッシュ0件。ファズ用lockfile内87依存のオフライン監査も合格した。
