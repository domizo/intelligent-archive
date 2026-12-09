# ADR 0020　画像の分類ラベルをローカルのテキスト検索に使う

2026-12-08採用。§12.3とR16の追加検証では、Apple Visionの画像分類 revision 2が生成する英語ラベルを検索対象にする。前回の画像類似検索で使った静止PNG/JPEGの入力検査、画像の向きを反映した長辺512 px以下への変換、Coreの原本検証とlocatorを再利用する。画像ごとの分類ラベルは信頼度順で最大8件を一時メモリに保持する。検索結果に採用したラベルと分類信頼度を含める。[Appleの画像分類サンプル](https://developer.apple.com/documentation/vision/classifying-images-for-categorization-and-search)・[前回の設計](0019-local-image-similarity.md)

語句一致では、ラベルに含まれる検索語の割合を求め、分類信頼度で重み付けする。ハイブリッドでは既存のローカルモデル `apple-word-en` でクエリと分類ラベルを別々にベクトル化する。語句一致0.7、コサイン類似度0.3を合わせて分類信頼度を掛ける。0.35未満のコサイン類似度は加点しない。モデルが語をベクトル化できないときは語句一致に戻り、経路を結果に含める。モデルが未導入ならハイブリッドの指定をエラーとして返す。語句一致モードではテキストEmbeddingを開かない。[AppleのNLEmbedding](https://developer.apple.com/documentation/naturallanguage/nlembedding)

試作は従来の `image-search-probe` featureを使う独立したexampleに置く。分類ラベルを原本の記述として固定する前に品質を評価できるよう、ラベルとテキストベクトルは実行中だけ保持する。既存のIntelligenceのテキスト索引とアーカイブ形式への書き込みは発生しない。英語以外や、分類語彙が画像の内容を捉えにくい場面の検索には別の評価が必要となる。[実測結果](../phase5-text-image-search.md)
