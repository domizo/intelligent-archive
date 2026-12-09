# Intelligent Archive Basic 0.1

実験形式のバイト仕様。拡張子の仮値は `.aiarc`。SQLiteのPhase 0成果物とは異なる。固定長構造の整数は符号なしlittle-endian、オフセットはアーカイブ先頭からの絶対位置、長さはバイト数、区間は半開区間とする。CBOR整数にはRFC 8949の符号化を用いる。すべての予約バイトはゼロ。ハッシュはBLAKE3の32バイト出力で、偶発的な破損の検証に使う。

## Header と Footer

| Header内の位置 | 長さ | 値 |
|---:|---:|---|
| 0 | 8 | `41 49 41 52 43 0d 0a 1a` |
| 8, 10 | 各2 | major=0, minor=1 |
| 12 | 4 | 64 |
| 16 | 8 | required flags。従来のBasicは0。bit0は後述のZstandard辞書圧縮 |
| 24 | 8 | optional flags、Writerは0 |
| 32 | 32 | 予約 |

Readerは不明なrequired flagsと0.1以外のバージョンを拒否する。optional flagsは保持し、未知の任意セクションを下記条件で読み飛ばせる。

複数世代を持つ履歴は別の[Snapshot 0.2形式](format-0.2.md)で格納する。Snapshot 0.2から特定の世代を書き出すと、本書の形式の独立したBasic 0.1アーカイブになる。

暗号化されたファイルは完全な0.1アーカイブを[0.3エンベロープ](format-0.3.md)に格納する。分離署名は本書のワイヤ形式を変えず、ファイル全体に結び付く。

| ファイル末尾96バイト内の位置 | 長さ | 値 |
|---:|---:|---|
| 0 | 8 | ASCII `AIARCFTR` |
| 8, 10 | 各2 | major=0, minor=1 |
| 12 | 4 | 96 |
| 16 | 8 | Directory位置 |
| 24 | 8 | Directory長 |
| 32 | 8 | 実ファイル長 |
| 40 | 8 | generation=1 |
| 48 | 32 | 格納したDirectoryのハッシュ |
| 80 | 16 | 予約 |

ReaderはHeader・末尾Footerを検査し、加算のオーバーフローを排除したうえでDirectoryの終端とFooterの先頭の一致を確認する。末尾から過去のFooterを探索しない。

## Section Directory

先頭は件数u32とゼロu32。各レコードは64バイトで下表の順序。Directory全長は `8 + 64 × 件数`、件数は2〜1024。ハッシュを検証してから内容を使う。

| 位置 | 型 | フィールド |
|---:|---|---|
| 0, 4 | 各u32 | type_id, flags |
| 8, 16 | 各u64 | offset, length |
| 24 | 32 bytes | stored_digest |
| 56 | 8 bytes | 予約 |

- 最初のセクションはオフセット64。以降は直前の終端から始まり、最後の終端はDirectoryの先頭。レコードは物理配置順、各type_idは一意。
- DATAはtype=1, flags=3、stored_digestはゼロ、空でもよい。METADATAはtype=2, flags=1、stored_digestは格納CBORのハッシュ。両者とも各1個必須。
- ZSTD_DICTIONARYはtype=0x400, flags=1、stored_digestは辞書のハッシュ。Headerのrequired bit0と同時に存在する。過去のReaderが未知の任意セクションとして許容したtype=0x400, flags=0は、引き続き未知の任意セクションとして扱う。
- ほかのtypeはflags=0、length>0の場合だけ読み飛ばす。full検証ではその格納ハッシュを確認する。bit0はREQUIRED、bit1はCHUNK_VERIFIED。定義外のflagsは拒否する。
- WriterはDATA、METADATA、必要な場合はZSTD_DICTIONARYの順で書く。Readerは各セクションの位置をDirectoryで解決する。

## METADATA

以下の順序の確定長CBOR配列。整数、文字列長、バイト列長、配列長には最短表現が必須。許容するプリミティブは必要な符号と範囲の整数、UTF-8テキスト、byte string、nullのみ。タグ、map、浮動小数点、無期限長、末尾余分データを拒否する。

```text
[1, [file_record, ...], [chunk_record, ...]]
file_record  = [id, path, kind, size, mode, mtime_sec, mtime_nsec, content_digest, chunk_ids]
chunk_record = [id, digest, raw_len, stored_offset, stored_len, codec_id]
```

- IDは各表で1始まりの連番u64。file_recordはpathのUTF-8バイトの辞書順。pathはルート相対で、すべての非ルート親は明示的なディレクトリ。ルート自身のレコードは含まない。
- 通常ファイル(kind=0)はsize:u64、原本ハッシュbytes32、順序付きの参照ID配列を持ち、参照raw_lenの合計はsizeと一致。空ファイルは空参照とBLAKE3(empty)。ディレクトリ(kind=1)はsize=0、content_digest=null、参照なし。
- modeはnullまたは0〜0777。mtimeは両方null、またはUnix秒i64とナノ秒0〜999999999。格納できる付加属性はこの2種。展開時にはホストの対応範囲と安全なアクセス権を適用する。
- chunk_recordのdigestは原本チャンクのbytes32。raw_lenは1〜1048576のu32。stored_offsetは先頭からの絶対位置。stored_lenは1〜raw_lenのu32。codec_id=0のRawは格納長と原本長が等しい。codec_id=1は単一の辞書不要のZstandardフレームで格納長が原本長より短い。通常フレームの完全消費、出力長、window上限、原本ハッシュを検証する。
- チャンクは物理配置順でDATAを隙間なく覆う。すべてのチャンクは参照される。同一原本の再利用は参照IDを繰り返す。Writerはdigestとraw_lenが一致した候補の原本バイトを比較してから共有する。
- 一覧には原本アクセスが不要。部分読込では対象チャンクの原本ハッシュを検証する。full検証では全通常ファイルの順序付き原本ハッシュも検証する。

## Zstandard辞書圧縮

Headerのrequired bit0、必須のZSTD_DICTIONARYセクション、1件以上のcodec_id=2チャンクは同時に存在する。従来のRawとZstandardも混在できる。旧Readerは未知の必須フラグとして拒否する。Snapshot 0.2への取り込みには辞書圧縮を指定せずに作成したBasic 0.1を使う。

辞書セクションには [RFC 8878 §5](https://www.rfc-editor.org/rfc/rfc8878.html#section-5) に従うZstandard辞書を1個、8〜4,096バイトで格納する。有効な辞書テーブルと非ゼロの辞書IDが必須。codec_id=2は辞書のIDを明示した単一のZstandardフレームで、原本長は1〜4,096バイト、格納長は原本長未満。codec_id=1と同じフレーム消費・出力長・window・チャンクハッシュの検査を適用する。codec_id=1のフレームは辞書を要しない。

構造検証には辞書の有無・位置・宣言長・チャンク参照を含む。Readerは一覧や構造検証のために辞書本体を読まず、codec_id=2の初回復元時に辞書本体のハッシュと形式を検査する。full検証では辞書を使う全チャンクを復元して検査する。

## 可搬パスとポリシー

UTF-8の相対パスを `/` で区切る。空要素、単独のピリオド・二点、制御文字、バックスラッシュ、Windows禁止文字 `:<>"|?*`、末尾ピリオド・半角空白、デバイス名を拒否する。デバイス名は拡張子付き、大文字小文字、COM/LPTの上付き¹²³を含めて検査する。綴りをそのまま保存し、正準等価とUnicodeの完全case foldingで一致する名前は衝突として扱う。展開時にも排他的作成が必要。

アプリケーションの初期上限はアーカイブ長、総論理サイズ、展開量が各1 TiB、パス4096バイト、要素255バイト、階層128、ファイルとディレクトリ合計100万、チャンク200万、参照総数400万、CBOR格納長256 MiB、メタデータ作業メモリ目安512 MiB。件数は残り入力長でも絞り、宣言値だけに基づく巨大な確保を避ける。1 MiBの原本チャンク長はバイト仕様の上限。Zstd window 8 MiB、1要求の範囲16 MiB、チャンクキャッシュ64 MiBは実行ポリシー。

## エラー

形式の破損は終了コード3、未対応の仕様や必須機能は4、OS I/Oは5、資源上限は6、危険なパス・衝突は7。検証失敗を有効なアーカイブとして公開しない。

参照規格は [RFC 8949](https://www.rfc-editor.org/rfc/rfc8949.html) および [Windowsのファイル名規則](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)。

## 固定ベクトル

[基本ベクトル](../fixtures/basic-0.1.aiarc) は417バイト、SHA-256は `1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf`。DATAは64..70、METADATAは70..185、Directoryは185..321、Footerは321..417。パスは `docs` と `docs/a.txt`。後者の原本は `68 65 6c 6c 6f 0a`、BLAKE3は `8e4c7c1b99dbfd50e7a95185fead5ee1448fa904a2fdd778eaf5f2dbfd629a99`。モード0644、mtimeは秒−1・ナノ秒1。メタデータの符号化は [Python検査ツール](../tools/inspect_fixture.py) の注釈付きバイト列と照合できる。

Phase 0のPython仮想環境で `python tools/inspect_fixture.py fixtures/basic-0.1.aiarc` を実行する。`--create <未存在パス>` は同じバイト列を独立生成する。Rustでの照合は `cargo test --locked -p aiarc-format t14`。

[辞書ベクトル](../fixtures/dictionary-0.1.aiarc)は4,962バイト、SHA-256は `4d92a5cbb68d99a853617655f5345a8d622d32f49eb5465b9591989776058edc`。codec_id=2の2ファイルとcodec_id=0・1各1ファイルを含む。独立した生成・照合コードは [dictionary_vector.py](../tests/phase5/dictionary_vector.py)。

## Universal Preview Protocol 1

Previewプロファイルは0.1のHeader・Footer・必須セクションを使い、任意セクションを追加する。Basic Writerは従来の2セクションを生成する。Preview Writerの順番はDATA、METADATA、PREVIEW_INDEX、必要に応じてPREVIEW_PAYLOADである。Readerは位置をDirectoryで解決する。

| type_id | flags | 内容 | 格納サイズ上限 |
|---:|---:|---|---:|
| 256 | 0 | PREVIEW_INDEX。存在がPreviewプロファイルを示す | 14,352 B |
| 257 | 0 | PREVIEW_PAYLOAD。索引順に連結した表示データ | 4 MiB |

各セクションのstored_digestは格納した全バイトのBLAKE3。索引を読むときにstored_digestを検査する。payloadの合計長が0ならセクション257を省略する。257だけを持つアーカイブは拒否する。通常の表示では選択したレコードのpayload_digestを照合する。full検証ではすべてのreadyレコードのメディア検査と両セクションのstored_digestの検査を行う。

索引先頭はASCIIの `IAPR0001` 8バイト、件数u32、レコード長u32（112）。整数はすべてlittle-endian。索引長はちょうど `16 + 112 × 件数` で、件数は0〜128。通常ファイルのID昇順、1ファイルにつき最大1レコード。同じIDを持つ原本のBLAKE3をMETADATAから取得し、source_digestが一致しなければstaleとして扱い、表示ペイロードを返さない。

| レコード内位置 | 長さ | 値 |
|---:|---:|---|
| 0 | 8 | file_id, u64 |
| 8 | 32 | source_digest, 原本BLAKE3 |
| 40 | 1 | status。0 ready、1 unsupported、2 error、3 stale |
| 41 | 1 | preview_kind。0 attributes、1 text_excerpt、2 thumbnail |
| 42 | 1 | mime_type。0 application/octet-stream、1 text/plain（UTF-8）、2 image/png。各kindに対応する値を使う |
| 43 | 1 | generator_id。1は `aiarc-core` |
| 44 | 2 | generator_version。1 |
| 46 | 2 | 予約0 |
| 48, 52 | 各4 | width, height。画像で1〜128、それ以外は0 |
| 56 | 4 | locator。テキストは原本先頭からのバイト数、それ以外は0 |
| 60, 64 | 各4 | payload_ref。セクション257の先頭からの相対offsetとlength |
| 68 | 32 | payload_digest, 表示バイトのBLAKE3 |
| 100 | 12 | 予約0 |

各offsetはそれまでのlengthの合計、全lengthの合計はセクション257の長さと一致する。個別length上限は128 KiB。readyのテキストは4096バイト以下、locatorとlengthが等しい。空のUTF-8テキストはlengthが0でBLAKE3(empty)を持てる。readyの画像は静止PNGのRGBA8・非インターレースであり、IHDR、1個以上のIDAT、IENDのみを含む。索引の寸法をIHDRと照合し、寸法上限を適用して画像をデコードしてからアプリへ渡す。テキストは改行・復帰・タブ以外の制御文字、双方向制御文字を拒否し、プレーンテキストとして扱う。属性レコードはunsupported・error・staleのいずれかで、寸法・locator・length・digestはゼロ。ファイル名、サイズ、モード、更新時刻の正本は通常のFileRecordにある。

生成時には先頭から128個までの通常ファイルを対象にする。対象のテキストはUTF-8文字境界で切り、PNG/JPEGは入力4 MiB、各辺2048 pxまでを上限にデコードし、縦横比を維持した長辺128 px以下のPNGを作成する。対応外形式や予算を超えた場合は属性表示へ戻る。破損した対応形式はerror。Quick Lookの代表候補はsource_digestが一致したready画像を優先し、画像がなければreadyのテキストを選ぶ。

[独立生成した679バイトの固定ベクトル](../fixtures/preview-1.aiarc) のSHA-256は `c52ff54ffb434a4bca35ad12e2ae08195c7045a2b81dbae10a17057e1437540a`。DATAは64..70、METADATAは70..185、INDEXは185..313、PAYLOADは313..319、Directoryは319..583、Footerは583..679。file_id 2の抜粋は `hello\n` の6バイト。[Python参照生成器](../tools/preview_fixture.py)・[ReaderとWriterの試験](../crates/aiarc-core/tests/preview.rs)

## Intelligence 1

任意セクション `0x0300` は閉じたSQLite索引を保持する。BasicとPreviewの必須構造は共通で、既存の0.1 Readerはこのセクションを読み飛ばして原本を復元できる。ワイヤの上限、更新順序、世代と出典の照合は[AI Context Protocol 1](ai-context.md)を参照。
