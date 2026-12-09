# FinderのQuick Lookでのファイル名検索の記録

このページはビルド13までの機能と検証の記録。現在のファイル名・パス検索はmacOSアプリの「パスを検索」で行う。[現在の操作方法](phase2.md#アプリで検索とプレビュー)・[検索をアプリに集約した設計判断](adr/0046-macos-search-and-media.md)

ビルド13では、ファイル名の一部をコピーしてからFinderで `.aiarc` のQuick Lookを開き、「ファイル名を検索」の「Paste」で照合した。検索結果から画像の表示と動画の再生・シークができた。「検索を閉じる」で読み込み済みの一覧に戻った。[当時の設計判断](adr/0045-quick-look-filename-search.md)

初期表示には先頭48件を表示し、以降は「続きを表示」で最大48件ずつ追加した。検索結果も最大48件ずつ読み込んだ。英字の大文字と小文字をそろえ、日本語の濁点・半濁点などの合成表記と分解表記を同じ名前として扱った。照合対象は項目名の部分一致で、検索語の上限はUTF-8で512バイトだった。画像・動画の形式と寸法の上限は原本プレビューと共通だった。[画像・動画の対応形式](quick-look-media.md)

## ビルド13の実機検証

このMacのFinderで安定したキー入力を確認できなかったため、ビルド13ではQuick Lookの検索欄への直接入力とReturnによる検索を見送り、ファイル名検索を「Paste」で提供した。

2026-12-09にApple SiliconのmacOS 26.6.2（25G83、APFS）で、ビルド13をローカルに配置した。従来のBasic 0.1（99件）をFinderで開き、初期表示が48件であることを確認した。「Paste」にコピー済みの `METADATA` を渡すと、97件目のMP4と98件目のMOVが見つかった。MP4を19秒にシークして再生でき、検索を閉じると最初の48件に戻った。検索パネルに直接入力欄は表示されなかった。Preview拡張のSHA-256は `27d0aa19cf3608d05adb02cc273ce5829f01eaadc9198492e0bc87b681fa68fc`。

書き込みと通信を禁止した検証でも、初期一覧にない49・50件目の画像と97・98件目の動画の検索、画像のデコード、MP4・MOVの再生とシークが合格した。一時フォルダーは空で、既存BasicのSHA-256は処理前後とも `d11bf2113642300695c67da0395cef58461bd36439a8f39832838653ad7cc9fa` だった。初期表示の原本DATA読み取りは7件すべて0 B。オフスクリーン描画8件とシステムサムネイル7件も合格した。Rustのworkspaceは85件合格、既存の除外1件。fmt、Clippy、RustとXcodeのReleaseビルドも通過した。[再現試験](../tests/macos/run_quicklook_media_checks.sh)・[システム検証](../tests/macos/run_system_checks.sh)

### ビルド13の初期表示

同じ2,000件入りのBasicで、先にビルド11、配置後にビルド13を計測した。各試行で要求元と拡張プロセスを起動し直し、OSのキャッシュを維持した。`QLPreviewView` に要求を渡す直前から最初の概要表示までの値で、Finderでスペースキーを押した瞬間からの時間は含まない。

| ビルド | 要求から描画までの中央値 | 最小–最大 | 拡張の準備開始から描画までの中央値 | 500 ms以内 |
|---|---:|---:|---:|---:|
| 11 | 212.772 ms | 196.220–222.865 ms | 38 ms | 5/5 |
| 13 | 336.666 ms | 303.129–341.642 ms | 38 ms | 5/5 |

両ビルドとも、初期の実読込は170,643 B、原本DATAは0 Bだった。今回の比較では準備開始までの時間に差が出た。拡張の準備開始から描画までの中央値は同じで、ビルド13も全5回で500 ms目標を達成した。要求から描画までの待ち時間全体が同等であることは確定できなかった。

## ビルド11までの実機と書き込み禁止試験

2026-12-09、macOS 26.6.2（25G83）、Apple Silicon、APFS、Xcode 27.2。実機Finderの検証には、変更前のCLIで作成した99件入りのBasic 0.1を使った。検証フォルダーには `.aiarc` だけを置いた。アーカイブのSHA-256は `d11bf2113642300695c67da0395cef58461bd36439a8f39832838653ad7cc9fa`。ビルド11のPreview拡張実行ファイルは `bcb69d3bed5d416f1d204250ffa60c3b1a8b38e404831fe426621115d3218b16`。

Finderでは初期一覧48件から直接検索し、`COLOR-BARS` で49件目のPNGを表示した。コピーした合成語句 `METADATA` を「Paste」ボタンで読み込み、97件目のMP4と98件目のMOVを得た。それぞれ19秒・11秒へシークし、そこから動画が再生されることを確認した。検索を閉じると最初の48件へ戻った。画像の検索語はアクセシビリティ入力、動画の検索語は「Paste」で入れた。

ビルド9と10では実際のキーボードで検索欄に入力できなかった。ビルド11でも、このMacの自動操作から検索欄への直接キー入力は確認できなかった。「Paste」からの検索と結果の操作はビルド11のFinderで確認済み。

書き込みと通信を禁止したプロセスでは、通常一覧の続きを開く前に検索から49・50件目のPNG・JPEGと97・98件目のMP4・MOVを見つけ、画像をデコードし、両方の動画で再生開始後と19秒へのシーク後の映像を確認した。結果が48件を超える検索、該当なし、キャンセル、通常一覧のページ送りも合格した。検索とプレビュー後も一時フォルダーは空で、アーカイブのSHA-256は変わらなかった。[再現試験](../tests/macos/run_quicklook_media_checks.sh)

Rustのworkspaceは85件合格、既存の除外1件。fmt、Clippy、Releaseビルド、C11ヘッダーとXcode Releaseの検証も合格した。検索が物理的に原本DATAを読まないこと、別アーカイブへの置き換えの拒否、日本語の合成・分解表記、項目名による照合はRustの試験で確認した。Finder用モデル16件、Quick Lookスナップショット48件、書き込み禁止の初期表示7件、オフスクリーン描画8件、システムサムネイル7件の回帰試験も合格した。

## ビルド11までの初期表示の比較

同じ2,000件入りBasicを別プロセスの `QLPreviewView` で開いた。各回でホストと拡張を起動し直し、要求から概要描画までを計測した。初期の読み込み量は各ビルドとも170,643 B、原本DATAは0 B。

| ビルド | 概要描画までの中央値 | 最小–最大 | 拡張の準備開始から概要描画までの中央値 | 500 ms以内 |
|---|---:|---:|---:|---:|
| ビルド7 | 200.5 ms | 189.8–206.1 ms | 39 ms | 5/5 |
| ビルド9（調整途中） | 308.6 ms | 278.6–372.0 ms | 52 ms | 5/5 |
| ビルド10（調整途中） | 298.3 ms | 273.0–389.2 ms | 53 ms | 5/5 |
| ビルド11 | 349.7 ms | 310.8–397.2 ms | 51 ms | 5/5 |
| ビルド7（ビルド11直後の再測定） | 332.0 ms | 308.5–769.4 ms | 62 ms | 4/5 |

ホストからmacOSが拡張へ要求を開始するまでの中央値は、最初のビルド7で105.9 ms、ビルド11で181.2 ms、ビルド7再測定で185.2 msだった。旧版でも再測定で全体時間が増加した。検索処理はどの測定でも開始していない。500 msの目標はビルド11の全5試行で達成し、旧版と同じ待ち時間であることは確定できなかった。

## Quick Lookのキーボード入力の調査

FinderのQuick Look内の検索欄で文字入力する製品例がある。SpacePeekとQuick X Folder Previewは、Finderからプレビューを開き、検索・フィルター欄に名前を入力する手順を公開している。公開情報で確認できるのは各製品の操作で、このMacへの導入・再現やReturnによる確定は今回の測定に含めていない。[SpacePeekの操作説明](https://spacepeek.space/features/search-inside-folders/)・[Quick X Folder Previewのキー操作](https://1dot.ai/QuickFolderPreview-macos#keyboard-shortcuts)

Appleは、拡張のビューを `QLPreviewingController` で提供する方法を公開している。`QLPreviewPanelDelegate` はアプリごとに共有されるパネルが未処理としたイベントを受ける。Finderが開いたパネルから拡張内の検索欄へ、任意のキーイベントを強制転送する公開手段は確認できなかった。AppKitでは入力欄の編集中、見えているコントロールの代わりにフィールドエディターの `NSTextView` が入力を受ける。[Quick Look拡張の公式仕様](https://developer.apple.com/documentation/quicklookui/qlpreviewingcontroller)・[パネルの制御](https://developer.apple.com/documentation/quicklookui/qlpreviewpanel)・[未処理イベント](https://developer.apple.com/documentation/quicklookui/qlpreviewpaneldelegate/previewpanel(_:handle:))・[フィールドエディター](https://developer.apple.com/library/archive/documentation/Cocoa/Conceptual/TextEditing/Tasks/FieldEditor.html)

FoldPeekではプレビューコントローラーのAppKitビューに `NSTextField` を置き、`controlTextDidChange` で絞り込む。FolderPeekでは、キー入力を要求する `NSHostingView` の中に `FocusState` 付きのSwiftUI `TextField` を置く。公開コードから確認できた両例の検索は入力に連動した絞り込みで、Returnによる検索確定は調査時点で確認していない。[FoldPeekの検索欄](https://github.com/ycl-2004/FoldPeek/blob/main/FoldPeekPreviewExtension/FoldPeekPreviewController.swift#L462-L486)・[FolderPeekの検索欄](https://github.com/wangm12/folder-peek/blob/main/Sources/FolderPeekUI/FolderChrome.swift#L196-L207)・[FolderPeekのホストビュー](https://github.com/wangm12/folder-peek/blob/main/Sources/FolderPeekUI/GlassChrome.swift#L4-L10)

このMacの診断ビルド12では、検索欄をクリックすると拡張内のウインドウが `key=true`、`canBecomeKey=true`、`active=true` を報告し、`NSSearchField` のエディターも存在した。しかし利用者の実機確認で文字は入らず、Returnでの検索は確認できなかった。アプリ側のフォーカス状態だけでは、入力が実際に配送されたことを示せない。診断ビルドは退避し、貼り付け検索を確認済みのビルド11を再登録した。ビルド11の今回の2,000件での初期表示は、中央値201.5 ms、5回すべて500 ms以内で、170,643 B・原本DATA 0 Bを読み取った。

並行して、専用のフィールドエディターを `NSCell.fieldEditor(for:)` で返す試作と、独立した非アクティブパネルでキーを受ける試作を、macOS 14向けの拡張モードで型検査した。実機でのイベント配送は未検証。後者は入力欄が別パネルになるため、Finder内の欄へ直接入力する要件と区別する。[専用フィールドエディターのAPI](https://developer.apple.com/documentation/appkit/nscell/fieldeditor(for:))・[非アクティブパネルのAPI](https://developer.apple.com/documentation/appkit/nswindow/stylemask-swift.struct/nonactivatingpanel)
