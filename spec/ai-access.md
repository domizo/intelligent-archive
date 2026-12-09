# AI Direct Access v1

Basic 0.1、Preview、Intelligenceの0.1コンテナを共通の `ArchiveReader<R: ReadAt>` で開く。追加セクション、再圧縮、モデルの準備は不要。0.2スナップショットと0.3暗号化の操作には従来のCLIを使う。直接アクセス用MCPはそれらを自動変換・解錠しない。[追加仕様](Intelligent_Archive_AI_Direct_Access_Addendum.md)・[コンテキストの格納仕様](ai-context.md)

## Discoveryと識別子

`get_bootstrap` はL0の `schema_version: 1`、アーカイブ全体の件数と論理サイズ、検証したDirectoryとMETADATAのBLAKE3、利用可能な機能、索引状態、実在する代表パスを返す。原本内容を自動掲載しない。0.1の世代値は1。`index_status` は新規Basicで `missing`、未検査の内蔵索引で `not_loaded`、検証後は `ready`。`fulltext_search` は検証済みの状態を表す。元の0.1形式の論理サイズ上限は1 TiB。ID、サイズ、位置はJavaScriptの安全整数に収まる。時刻やoptional flagsが安全整数を超える場合、AI経路の対応フィールドは十進文字列を使う。

MCPの `archive_id` はサーバー起動ごとに払い出す識別子。CLIのBootstrapは単一入力を `local` として表示する。識別子をファイル名やアクセス権として再利用できない。`file_id` またはアーカイブ内の `path` を一方だけ指定する。ホストのファイルを探索する操作は提供しない。

## APIとツール

| 操作 | 契約 |
|---|---|
| `list_archives`, `inspect_archive` | 許可されたファイルの表示名とID、構造情報、初期I/O。 |
| `get_bootstrap`, `get_context` | L0 Bootstrap、L1 一覧または属性、L2 保存済み要約、L3 検索、L4 原本UTF-8、L5 原本範囲。`level` は `L0`〜`L5` の文字列。 |
| `list_files`, `get_metadata` | L1の属性とdigestはメタデータから取得。`list_files` は最大100件。返された `next_cursor` を同一archive・prefixで使い、期限切れ・サーバー再起動後は先頭から再取得する。 |
| `search` | `query`, `mode`, `filters`, `top_k`, `allow_scan`, `allow_fallback`。フィルターには `prefix`, `extension`, `min_size`, `max_size`。`next_cursor=null`、打ち切り時は対象を絞って再検索する。 |
| `read_text` | 原本ビューは `offset` と `max_bytes` を指定（既定0と4 KiB）。UTF-8境界の完全な範囲を `text` に返し、`next_offset` で続きを読める。本文中のBOM・改行を保存する。不正UTF-8、途中の開始位置、バイナリ制御文字は拒否。次の1文字にも満たない予算はエラー。既存の索引内テキスト表示は `segment_id`・`cursor`・`limit` の契約を保つ。 |
| `read_range` | `offset`, `length` の半開区間を厳密に検査し、`data` にBase64で返す。末尾の長さ0は有効。ディレクトリ、負数、加算オーバーフロー、範囲外は拒否。 |
| `get_summary`, `get_preview` | 保存済みの派生情報または未収録の状態。 |

MCPの入力JSON Schemaは `tools/list` から取得できる。`read_text` では `offset`・`max_bytes` と派生テキスト用の `segment_id`・`cursor` の混在、または `limit` と `max_bytes` の同時指定を実行時にも拒否する。`get_context` のL4には原本ビューの引数を使う。通常応答は `structuredContent` と互換用 `content[0].text` のJSONを使用する。大きいBase64応答は互換用JSONから取得する。`isError` の場合は `code` を判定し、JSON-RPC自体のエラーと区別する。代表的なコードは `ACCESS_DENIED`, `ARCHIVE_CHANGED`, `NOT_FOUND`, `INVALID_ARGUMENT`, `INVALID_UTF8`, `OUT_OF_RANGE`, `INDEX_NOT_AVAILABLE`, `LIMIT_EXCEEDED`, `CANCELLED`, `IO_ERROR`, `CORRUPT_ARCHIVE`。起動時の索引不一致は起動エラー。未知の追加出力フィールドは読み飛ばせる。[主要な結果のJSON Schema](ai-access.schema.json)・[MCP Tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

`locator.start` と `locator.end` は原本UTF-8またはバイナリの0始まりバイトオフセットで、終端を含まない。行番号・モデルのトークン番号ではない。`source_digest` は原本のBLAKE3、`is_derived` は派生レコードを示す。部分取得は交差したチャンクを検証し、`integrity.file_verified=false` とする。`truncated` と `next_offset` は表示した範囲と残りを示す。

## 決定的な検索と索引

`auto` は利用可能な索引またはメタデータを選ぶ。Basicでの原本走査は `mode=literal, allow_scan=true` およびprefix/extensionの指定で有効になる。大文字小文字を区別したUTF-8部分一致を64 KiBずつ走査し、一致位置を正確な原本位置として返す。保存済み索引がある場合は既存のindexed literalも使える。`fulltext` はFTS5 unicode61/trigramと既存の短い日本語検索、`semantic` と `hybrid` は既存の対応モデル・ベクトルで動作する。`mode_requested`, `mode_used`, `route`, `missing` が実行経路を示す。`coverage` は索引全体、`scope_coverage` は今回のフィルター適用後の件数、失敗・未対応・未収録・上限、完全性を示す。`estimated_tokens` は既存のバイト長による概算値。[検索エンジン](../docs/phase3-search.md)

`.iaidx` は任意のローカルキャッシュ。先頭8 Bの `IADAIDX1`、32 BのDirectory digest、32 BのSQLite本体のBLAKE3に、既存形式のSQLiteを続ける。METADATA digest、原本digest、抽出器・トークナイザーの世代も検査する。格納済みのFTS表に任意SQLを発行せず、検証できた本文からメモリ内で検索表を組み直す。読み込み時と検索時に原本DATAは不要。schema・原本・世代が変わった索引は再生成する。索引作成は1ファイル256 KiB、合計本文4 MiB、8,192ファイル・8,192セグメントの従来の上限を引き継ぐ。公開済みデータを置き換えずに新しいパスへ発行する。

## 予算と停止

- MCPは1〜4アーカイブを許可し、同時に2操作・同一アーカイブで1操作まで。ツールの期限は3秒。OSやSQLite内部にある処理は協調停止のため、占有中のワーカーを終了まで同時実行数に含める。
- MCPの原本範囲は256 KiB、テキストは64 KiB、クエリは256 B、結果は50件まで。入力1フレーム16 KiB、応答512 KiBまで。メタデータはアーカイブごとに4 MiB、Readerのメタデータ作業領域は32 MiB、検証済みチャンクキャッシュは2 MiB。索引画像には独立した64 MiBの上限がある。
- 通常の呼出しは物理8 MiB・256 reads、原本デコード8 MiBまで。リテラルは走査32 MiB・200ファイル、原本デコード64 MiBまで。時間・件数・範囲の制約による部分結果は `scope_coverage` に表示する。I/Oに入った後の拒否でも、消費した作業は予算に数える。
- サーバー全体の物理読込、原本デコード、論理走査はそれぞれ256 MiB、stdout全体は16 MiBまで。起動環境の `AIARC_MCP_SESSION_IO_BYTES`, `AIARC_MCP_SESSION_DECODE_BYTES`, `AIARC_MCP_SESSION_SCAN_BYTES`, `AIARC_MCP_SESSION_OUTPUT_BYTES` で上限を小さくできる。ツール引数から上限を上げることはできない。
- `opening_io`・`request_io` はアプリケーションの `ReadAt` による計数。`original_data_bytes`, `sidecar_index_bytes`, `raw_decoded_bytes`, `cache_hits`, `logical_scan_bytes` を区別する。OSの物理ディスク読み込みやLLMの課金トークン数は表さない。

Rust側では `ArchiveReader::{inspect,list,stat,read_range}`、`aiarc_intelligence::access::{bootstrap,resolve,metadata,read_text}`、`direct_search::{search,build_sidecar,load_sidecar,ScanBudget}` を共用する。[根拠と検証](../docs/ai-direct-access.md)・[安全性](../docs/security.md)
