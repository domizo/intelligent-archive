# ADR 0019　ローカルの画像類似検索にApple Visionを使う

2026-12-08採用。§12.3とR16の初回検証では、画像をクエリにしてアーカイブ内の静止PNG・JPEGを順位付けする。macOS 14以降のApple Vision `VNGenerateImageFeaturePrintRequest` revision 2を指定し、同じrevisionの特徴量を `computeDistance` で比較する。同距離は正本のファイルID順とする。既知のローカルモデルキャッシュでは画像とテキストを同じ空間に埋め込むモデルを確認できなかった。[Appleの画像類似検索サンプル](https://developer.apple.com/documentation/vision/analyzing-image-similarity-with-feature-print)

既存のIntelligenceの索引はUTF-8セグメントと正規化したテキストベクトルを扱う。今回の画像特徴量はVisionが生成・比較する観測値としてメモリに置く。モデルの追加とファイル形式の変更を切り離せるよう、`aiarc-intelligence` の任意featureでビルドする検証用exampleとした。既存Coreで原本を読み、結果のファイルID・パス・BLAKE3と半開区間 `[0, size)` は正本のFileRecordと既存のLocator型を使う。[Intelligence形式](../../spec/ai-context.md)・[Appleの距離計算API](https://developer.apple.com/documentation/vision/vnfeatureprintobservation)

ImageIOで実際の形式・フレーム数・寸法を確認し、埋め込みサムネイルに頼らず原本から向きを反映した長辺512 px以下の画像を作る。その画像をVisionのScaleFitに渡す。原本は1件4 MiB、各辺2,048 px、画像候補128件、候補の原本読込合計64 MiBで制限する。検索結果は全クエリが成功し、ソースの同一性を最後に確認してから返す。Visionが利用できない場合は対応不可として終了する。[検証結果と上限](../phase5-image-search.md)
