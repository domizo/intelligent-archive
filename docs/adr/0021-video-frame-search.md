# ADR 0021　動画の検索結果に実フレーム時刻を付ける

2026-12-08採用。§12.3とR16の動画検証では、AVFoundationで動画を1秒間隔にサンプリングし、既存のApple Vision FeaturePrint revision 2でクエリ画像と比較する。AVFoundationへ要求した時刻と取得した画像の実時刻を両方返す。結果の時刻を解釈するときは実時刻を使う。元の動画は既存のファイルID、パス、BLAKE3、原本全体のバイト範囲で特定する。[Appleのフレーム生成と実時刻](https://developer.apple.com/documentation/avfoundation/creating-images-from-a-video-asset)・[静止画の設計](0019-local-image-similarity.md)

Coreが原本ハッシュまで確認した動画だけを、専用の一時ディレクトリーで読み取り用のファイルとして扱う。アーカイブ内のパスは一時ファイル名に使わない。AVFoundationは外部参照を禁止し、自己完結したトラックとH.264の映像を確認する。読み取りとフレーム生成は入力サイズ・長さ・枚数で制限する。検索結果や特徴量は元のアーカイブに書き込まない。ローカル実行で使うAVFoundationとVisionは、任意の `video-search-probe` featureから利用する。[AVURLAssetの参照制限](https://developer.apple.com/documentation/avfoundation/avurlassetreferencerestrictionskey)・[検証結果と上限](../phase5-video-search.md)
