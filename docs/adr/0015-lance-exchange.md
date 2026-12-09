# ADR 0015　Lanceテーブルと原本locator

2026-12-08採用。仕様書§11.3の検証として、Lanceへの書き出しと、Lanceから新しいIntelligent Archiveへの読み込みを行う。LanceとArrowの依存はPythonの検証ツールに置く。Rust側は既存のReader、Intelligenceの抽出器とベクトル検証、BasicのWriterを使う。[仕様書](../../DEVELOPMENT_SPEC.md)・[Lanceの読み書き](https://lance.org/guide/read_and_write/)

## 原本・抽出テキスト・Embedding

原本テーブルは画像とテキストの全バイトを保持する。セグメントテーブルにはUTF-8本文と抽出器、原本の開始位置と終端を記録する。位置は0始まりで終端を含まない。Embeddingのテーブルは、同じモデル記述子に属するベクトルをArrowの固定長float32リストとして保持し、セグメントIDで参照する。原本ファイルIDは転送元における識別子である。新しいアーカイブではパスとBLAKE3を照合し、再構成したセグメントのIDにベクトルを結び付ける。[既存のContext仕様](../../spec/ai-context.md)・[Lanceのデータ型](https://lance.org/guide/data_types/)

## 取り込みと検証

Lanceの原本を専用一時ディレクトリーに書き出し、Coreでアーカイブを作成する。セグメントはアーカイブ内のUTF-8原本から再生成し、Lanceのパス、ダイジェスト、バイト範囲、抽出器、本文と照合する。Embeddingは格納済みの値を同じモデル記述子とともに取り込み、次元とL2正規化を検査する。新規出力の公開にはCoreの排他書き込みを使う。[排他的な出力](0003-filesystem.md)・[ローカルモデルとベクトル検証](0010-local-search-and-models.md)

検証対象はローカルで作成した入出力用テーブルと画像・テキストの原本である。原本バイトの一致とEmbeddingの転送時の一致はそれぞれ照合する。Embeddingが記載されたモデルから生成されたかの証明には、信頼できる生成元や署名が別途必要になる。[技術検証の結果](../phase4-lance.md)
