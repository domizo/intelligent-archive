# ADR 0038 Finderからのアーカイブ作成

2026-12-09採用。Finderの選択項目を既存の作成画面へ渡すmacOS Serviceを、アプリ本体から提供する。`NSSendFileTypes` でファイルURLを受け取り、`NSRequiredContext` でFinderに絞る。英語タイトルを `NSMenuItem.default` に設定し、日本語は `ServicesMenu.strings` に訳を置く。共通の親フォルダを保存先の初期値として表示し、システムのフォルダ選択パネルで書き込み権限を得る。 [AppleのServices仕様](https://developer.apple.com/library/archive/documentation/Cocoa/Conceptual/SysServices/Articles/properties.html)

選択項目はC ABIの `ia_pack_selection` から既存のWriterに渡す。複数選択では各ルートの名前を最上位に保持し、単一選択では既存の格納方法を使う。Writerの名前検証、同時変更の検出、新規出力の排他公開を使用し、原本を別の作業フォルダへ複製する工程を省く。

App Sandboxのファイル権限は選んだ項目やフォルダに限られる。macOSでは `O_NOFOLLOW_ANY` で上位ディレクトリを読み取り用に開かずに渡り、必要な末端を開く。選択項目の親は `O_SEARCH` で名前の検索だけを許可し、出力先の包含判定はディレクトリのデバイス番号とinodeで照合する。App Sandboxのエンタイトルメントは従来のユーザー選択ファイル読み書きを使う。 [実機と回帰試験](../phase5-finder-service.md)
