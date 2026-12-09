# Basic 0.1 の構成

目的は、原本を単一のファイルに可逆保存し、人やプログラムが一覧と必要な範囲だけを読めるようにすること。正式な公開仕様に先立つローカル開発版である。

`aiarc-cli → aiarc-core → aiarc-format` がBasicの依存関係。CLIは引数・出力契約を、Coreはファイルの取得・検証・作成・展開を、Formatはバイト表現と参照の整合性を担当する。

Writerはファイル単位にFastCDCで分割する。BLAKE3と長さが一致する候補は復元してバイト比較し、同一の原本チャンクへの参照を共有する。格納はZstandard単一フレーム、またはRaw。分割設定はWriterの選択で、Readerは記録されたチャンク表を使う。

Readerはファイルハンドルに結び付いたReadAtからHeader、Footer、Directory、METADATAを読む。元ファイル内のチャンク末端を索引化するため、範囲の両端を二分探索できる。DATAは要求時に取得・検証し、アーカイブ単位にキャッシュする。全メタデータはメモリに展開する。非常に大きいメタデータのページ化は将来の仕様変更候補。

Preview 1は任意の索引・表示データセクションを追加する。0.1 Readerは未知の任意セクションの物理範囲を検査し、fullで格納ハッシュを調べる。macOSアプリ、Quick Look Preview、Thumbnailの3つのターゲットは `aiarc-ffi → aiarc-core → aiarc-format` を共有する。Quick Lookは概要・先頭48件・最大1つの検証済み表示データを取得する。[Previewプロトコル](adr/0007-preview-protocol.md)・[macOS統合](adr/0008-macos-quicklook.md)

索引のメモリコスト、キャッシュの排他制御と採用理由は[ReadAtのADR](adr/0004-read-at.md)を参照。

Intelligence構成では、CLIとMCPが `aiarc-intelligence → aiarc-core` を共有する。正本は従来のMETADATAとDATAで、SQLite FTS5、抽出型要約、Embeddingは選んだ原本から再生成できる。MCPサーバーは許可済みのReaderを保持し、本文索引を初めて必要とする操作で読み込む。属性の照会と原本範囲の照会はCoreの既存APIを使う。[任意セクションのADR](adr/0009-intelligence-section.md)・[モデルと検索経路のADR](adr/0010-local-search-and-models.md)・[MCPの予算と実測](phase3-mcp.md)

HTTP対応CLIは同じReaderに `aiarc-http::HttpSource` を渡す。格納バイトの取得と接続先・版の検査はHTTPクレートが行い、Coreがメタデータ・チャンクを検証する。Intelligenceは取得経路にかかわらず同じSQLite索引を解釈する。[HTTP RangeのADR](adr/0011-http-range-reader.md)
