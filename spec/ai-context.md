# AI Context Protocol 1

ローカル直接アクセスでは、索引のないBasicからもL0・L1・L4・L5を取得できる。L3には明示的な限定走査と任意のローカルFTS索引を利用できる。L4で原本バイトをUTF-8として返す場合は `is_derived=false`、保存済みの抽出セグメントは `true` とする。[直接アクセス契約](ai-access.md)

Intelligenceは原本から再生成できる派生情報を1つの任意セクションに格納する。元のアーカイブのデータ構造、パス、ファイルID、原本のBLAKE3、生成時点のメタデータが出典の正本となる。対象に選んだファイルだけから本文・セグメント・任意の要約を生成する。[コンテナ0.1](format-0.1.md)・[要件 §10](../DEVELOPMENT_SPEC.md)

## コンテナ

| Directory項目 | 値 |
|---|---|
| type_id | `768`（`0x0300`）、1アーカイブに最大1個 |
| flags | 0 |
| offset, length | 単一の閉じたSQLiteデータベースの位置とバイト数。読込と生成の上限は64 MiB |
| stored_digest | SQLiteイメージ全体のBLAKE3、32バイト |
| ファイル全体 | HeaderとFooterは0.1、generationは1。DirectoryとFooterのハッシュ・長さは新しい配置に対して計算する |

DBはアーカイブに埋め込み、SQLiteのWAL、SHM、ジャーナルを別途添付しない。Basic Readerでのopen、inspect、一覧、範囲取得ではこのセクションの内容を読み込まない。存在を確認した時点のprofileはIntelligenceであり、検索可能性は別途検証する。Previewも含むときは `has_preview` と `has_intelligence_index` が両方trueになる。full検証は全原本の整合性と索引の格納digestを確認する。SQLの内部整合性と現在の原本への結び付きを検証するのは検索実装の責務となる。

索引の取得は、同一のReadAtハンドルから長さ上限を確認した後に当該範囲を読み、BLAKE3とファイル同一性を確認する。索引がない場合、上限超過、破損、設定の失効は別の状態として扱う。正本METADATAとの照合用のdigestはDirectoryが保持する格納CBORのBLAKE3である。これにはパス、属性、原本digest、チャンク参照とチャンク表が含まれる。ハッシュは誤りを検出するためのもので、発行者の認証は別途必要になる。

Writerは、開いた元アーカイブのHeaderと該当する既存セクションをそのままコピーし、最後にSQLite、Directory、Footerを書く。すでに末尾に索引がある場合は、その範囲を新しいSQLiteに置き換えて新規アーカイブを作る。選択解除したファイルの過去の索引バイトを取り残さない。完成したステージングに対してfull検証と元ハンドルの同一性チェックを行い、未使用の最終名へ排他的に公開する。互換性のある任意セクションのバイトと絶対位置も保持する。索引の後ろに他社拡張等を持つアーカイブを読めるが、位置参照を壊す恐れがあるため、この版のWriterはその再構成を `Unsupported` で拒否する。

## 提供する情報の段階

| 段階 | 読み取り対象 |
|---|---|
| L0 | 検証したアーカイブの概要・件数・利用可能な派生情報 |
| L1 | 正本METADATAに記録されたパス、形式、サイズ、属性、原本digest |
| L2 | opt-inで作成したファイル要約と出典、または未収録状態 |
| L3 | 指定クエリで検索した根拠セグメント、経路、カバレッジ |
| L4 | セグメントに記録された抽出テキストと原本内の位置 |
| L5 | 指定された原本ファイルの検証済みのバイト範囲 |

テキストの位置情報はUTF-8原本先頭からの0始まりバイトオフセットで、半開区間 `[start,end)` を用いる。行番号、ページ番号、時刻を捏造せず、実測できない位置はnullにする。派生セグメントと要約には `is_derived` を付け、範囲・切り詰め・抽出器・モデル・原本digestを区別して伝える。応答の原本確認には保持中のReaderのfile_id/pathとバイト範囲を使う。

SQLiteテーブル、トークナイザー、セグメント化、選択時の予算とモデル照合は[検索実装の仕様](../docs/phase3-search.md)に記す。

## 固定ベクトル

[Intelligence 1](../fixtures/intelligence-1.aiarc) は49,633 B、SHA-256は `b3141344a6483640adcee1d945b6e280ffdf7ff10743cfe2ba92e0c846ce311d`。Basic固定ベクトルのDATA・METADATAを保持し、185..49,337に49,152 BのSQLiteイメージを格納する。ファイル2の `docs/a.txt`、本文 `hello\n` から1セグメントを作成し、両FTS表のrowid 1で検索できる。要約とベクトルは未収録。PythonのSQLite 3.51.0で生成し、ワイヤの構築・照合に独立した[参照スクリプト](../tools/intelligence_fixture.py)を使用した。`--create` は未使用パスを必要とする。異なるSQLiteビルドは同じ論理レコードを異なるページバイトに直列化できる。

## 任意のベクトル表現 IAVEC001

SQLiteの `vector_cache.payload` は最大16 MiB。先頭8 BがASCIIの `IAVEC001`、続く4 Bはモデル記述子のUTF-8 JSON長、次がそのJSON（最大4,096 B）、次の32 Bはセグメント集合のBLAKE3、次の4 Bはベクトル行数。以降の各行は0始まりのセグメント通番（4 B）と、次元数個のIEEE 754 Float32からなる。数値はすべてlittle-endian。通番は昇順・一意、次元数は1〜2,048、成分は有限で、L2ノルムの二乗と1の差は0.002以下とする。行数・行長・全長が一致し、余剰バイトがないことを検査する。語彙に該当しないセグメントは行を作らず、収録行数をcoverageに記録する。

モデル記述子は `id, revision, dimension, dtype, metric, normalization, preprocessing, license` を持つ。検索側のモデルが全フィールドで一致するときに限りコサイン類似度を計算する。セグメント集合は世代1の正規順（file ID・開始位置）で順に束縛する。各レコードについて `[file_id,path,source_digest,segment_id,locator,extractor,truncated,text]` をUTF-8のcompact JSONでシリアライズし、その長さ（u64 little-endian）とJSONをBLAKE3 derive-keyコンテキスト `Intelligent Archive Phase 3 vector sources v1` に順次入力する。locatorのキー順は `type,start,end`、extractorは `id,version`。世代1の実装にはserde_jsonのエスケープ規則を用いる。[参照実装](../crates/aiarc-intelligence/src/vector.rs)

## コンテキストのSQLiteスキーマと世代

現行世代は `aiarc-context/1;utf8/1;lines=2048B;overlap=256B;unicode61+trigram/1`。SQLiteページは4,096 Bで、ロールバックジャーナル形式の閉じたDBイメージを保存する。必須テーブル／FTSの正確なDDLは[世代1のschema.sql](../crates/aiarc-intelligence/src/schema.sql)に定める。FTS5の内部テーブルにはSQLite自身が生成する形式を使う。

- `index_info` にはsingleton=1の1行を置く。generationを上記のUTF-8文字列、metadata_digestを32 BのBLOBとして記録する。
- `documents` は選択されたファイルごとにfile_id、原本32 B digest、status、本文、任意の要約を持つ。原本のパス・種類・サイズの正本はMETADATA。対応する本文は `indexed`、処理対象外の形式は `unsupported`、失敗は `failed`、資源上限は `limited`。検索側はfile_idから元の通常ファイルを解決し、digestとの一致を確認する。本文自体の長さとBLAKE3も検証する。
- 連番はfile_idの昇順、ファイル内の開始位置順。最大2,048 UTF-8バイトに収め、終端付近に改行があれば行境界を優先し、次セグメントとは256 Bを目安に重ねる。UTF-8文字の途中で分割しない。識別子は `seg-{file_id}-{start}` で、`start` は原本の開始バイト。セグメントの本文、location、extractorを出力時に再構成する。語彙モデルのtoken数とは独立したバイト単位である。
- `word_search` と `gram_search` はcontentless FTS5で、各セグメントに1始まりのrowidを割り振る。対応トークナイザーはunicode61、trigram。未信頼の格納インデックスのSQLを実行する代わりに、現在の実装は許可したDDLと正本に束縛した本文から、読み取りハンドルごとに新しいメモリ内FTSを構築する。
- 要約を要求した場合の原本先頭抜粋は384 UTF-8バイト以内で、`summary-{file_id}` と `extractive-leading-text` version 1を明記する。モデルを選択していない場合は `vector_cache` に行を保存しない。

世代、原本digest、抽出器、分割、モデル記述子・前処理の変更はキャッシュの再生成を必要とする。正確な位置を持たない属性ヒットのlocator／segment_id／extractorはnullを許容する。MCPに渡す際の応答上限は検索DBの格納上限と区別して適用する。
