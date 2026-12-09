# Phase 2　Preview形式と大規模アーカイブの検証

2026-12-08、macOS 26.6.2 arm64のローカルAPFSで検証した。Preview WriterはPNG/JPEGの長辺128 px以下のサムネイル、UTF-8抜粋、未対応・エラーの属性を記録する。Readerはfile_idと原本BLAKE3を照合し、古いプレビューをstaleとして返す。Basicの原本・メタデータの形式は0.1を維持する。[バイト仕様](../spec/format-0.1.md)・[採用理由](adr/0007-preview-protocol.md)

## 正しさと互換性

| 試験 | 実測結果 |
|---|---|
| 旧Readerで新しいPreviewを開く | 旧releaseのinspectが任意セクション256・257をスキップ。full検証、展開後の全パス・全バイト照合が成功。  |
| 新Readerで従来Basicを開く | 旧固定ベクトルをBasicとして読み、代表プレビューを未収録として返した |
| 画像・抜粋の復元 | 320×160のPNGとJPEGから128×64の静止PNGを作成し、原本と独立して取得。UTF-8文字境界での切り詰め、空テキスト、破損画像、制御文字、画像寸法超過も検査 |
| 選択的アクセス | 679 Bの固定ベクトルをopen・listしてから代表抜粋6 Bを取得。DATAの読込0 B、選択後のI/Oはオフセット313から6 Bの1回 |
| 上限・異常系 | 個数超過、file_id、範囲、種別、予約値、索引・payloadのBLAKE3、IHDR寸法と索引の不一致、staleでペイロードを返さないことを検査 |
| 単一ファイル・取消 | 単一入力で作ったBasicは同じ1ファイルを含むディレクトリから作ったBasicとバイト一致。公開直前の取消で出力先は未作成 |

Defaultと画像生成機能を無効にした単独Coreの両方で、上記をカバーするPreview統合試験5件が成功した。ReaderとPNGペイロードの完全検査は両構成で同じ経路を通る。CLI単体の通常依存に含まれる画像関連ライブラリはPNG検証用のpng。アプリのCoreは既定featureの `image-previews` によりimage・moxcms・JPEGデコーダーも使用する。単独Coreでこのfeatureを無効にすると、テキストと属性の生成は継続し、画像生成はunsupportedを返す。[回帰試験](../crates/aiarc-core/tests/preview.rs)

## 8 GiBの疎ファイル

単一の原本 `sparse-8GiB.bin` は8,589,934,592 Bのゼロ列で、データの格納方式はRAW。長さがそれぞれ異なる8,225個のチャンクで一意性を保ち、DATA全体を1つの疎領域として作成した。アーカイブの見かけの長さは8,590,419,646 B、APFSの割当は491,520 B（480 KiB）。原本BLAKE3は `875283713208b0d6be59b2c6862b0a3cfdd8ebe5366b815e34dfffd98554ef26`。

| 操作 | 経過時間 | Readerの読込 |
|---|---:|---|
| open、inspect、list、代表候補の有無 | 1.046 ms | 4回、485,054 B。DATAとの重なり0 B |
| full検証 | 8.951秒 | RAWの8,589,934,592 B全量。各チャンクと原本全体のBLAKE3が一致 |

1試行の開発用fixtureである。実測時間はこのMacと疎なゼロデータに対応する。出力先には未使用のファイル名を指定する。生成器は検証完了後に新規公開する。[生成器](../crates/aiarc-core/examples/large_preview_fixture.rs)

```sh
cargo run --release --locked --offline -p aiarc-core --example large_preview_fixture -- /path/to/new/07-Large.aiarc
```

## パーサのファズ検証

既存のparse_archiveにPreviewの索引単体、個別のプレビュー取得、代表選択を加えた。Basic、Preview、索引、既存の断片を含む7シードで実行し、61秒・2,664,143入力でクラッシュ0件だった。[ファズ対象](../fuzz/fuzz_targets/parse_archive.rs)
