# ADR 0008　Finderとアプリが同じReaderを使う

2026-12-08採用。Phase 2ではApple Siliconに対応し、デプロイメントターゲットをmacOS 14とする。検証実機はmacOS 26.6.2。配布前のローカル開発用にUTType `org.intelligentarchive.local.archive`、Bundle ID `org.intelligentarchive.local.viewer` とその子IDを使用する。アプリが `.aiarc` のUTTypeをexportし、2つの拡張が同じ型を宣言する。開発用署名はad hocとする。[Appleの型宣言仕様](https://developer.apple.com/documentation/uniformtypeidentifiers/defining-file-and-data-types-for-your-app)

SwiftUIアプリはAppKitの選択パネルから権限を得る。作成と部分展開では、選択した親フォルダ内の未使用名へCoreが排他的に公開する。親フォルダを選ぶことで、ステージングと最終出力の両方をApp Sandboxの許可範囲内に置く。開いたアーカイブは1個のReaderを保持し、一覧のページング、検索、選択プレビュー、部分展開で再利用する。[FFIの所有権・キャンセル・予算](../phase2-bridge.md)

Finderのスペースキーには表示用のNSViewController、アイコンにはQuickLookThumbnailingの描画コンテキストを使う。アプリと拡張は共通の静的ライブラリをリンクする。拡張が呼ぶ概要取得の経路には原本の展開処理がなく、読み取り区間・時間・件数を制限する。画像は埋め込みデータのdigestを検証し、ImageIOで型・フレーム数・寸法を確認して描画する。テキストはプレーンテキストとして表示する。両拡張はApp Sandboxを有効にし、ネットワーク権限を要求しない。[Appleのプレビューコントローラ](https://developer.apple.com/documentation/quicklookui/qlpreviewingcontroller)・[サムネイル拡張](https://developer.apple.com/documentation/quicklookthumbnailing/providing-thumbnails-of-your-custom-file-types)

アプリ配布、正式ID、証明書、最小対応OSでの実機試験はそれぞれ別の判断と検証を必要とする。今回の署名はこのMacでの検証に使用した。
