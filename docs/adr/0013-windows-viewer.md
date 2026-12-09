# ADR 0013　Windows用ビューアーとプレビューの表示場所

2026-12-08採用。仕様書§11.3はWindows版CLIの安定性を確認したうえでGUIとプレビュー方式を検討する。Windows x64の固定NTFSではCore CI、Mac製アーカイブの日英検索・原本照合、Python SDKの18件の共通試験が完了している。[Core CI](../r06.md)・[Windows SDK実機試験](../phase4-python.md#windows実機での結果)

## 閲覧と描画

Windowsにある.NET FrameworkのWindows Formsで、ローカルファイルを閲覧する。ファイルを開くダイアログ、一覧、テキスト、画像の描画は標準コントロールが担当する。RustのReaderを呼ぶ境界にはmacOSアプリと同じC ABIを使う。アーカイブ構造、ファイルIDと原本ダイジェストの対応、埋め込みプレビューの完全性を一か所で検証できる。[C ABI](../../crates/aiarc-ffi/include/aiarc.h)・[プレビュー形式の設計](0007-preview-protocol.md)・[Windows Formsの構成](https://learn.microsoft.com/en-us/dotnet/desktop/winforms/overview/)

Tauriも検討した。WindowsではWebView2で表示し、開発にMicrosoft C++ Build Toolsを使用する。今回の一覧、パスの絞り込み、静止画と短いテキストの表示はWindows標準のコントロールで完結するため、既存のRust用クロスコンパイラと実機にある.NET Frameworkを利用する構成を選んだ。[TauriのWindows開発要件](https://v2.tauri.app/start/prerequisites/#windows)

## エクスプローラーとの関係

今回の表示場所はビューアー内とする。エクスプローラーのプレビューウィンドウへの統合には、ファイル種別に対応するハンドラーの登録と、シェルのプレビューホストから受け取る入力の扱いが加わる。将来実装する場合は、Microsoftが推奨するストリーム初期化をCoreの部分読み取りに接続し、既定の低整合性ホストでキャンセル・破損入力・描画時間を検証する。正式な配布識別子と登録方法はその段階で決定する。[Microsoftのプレビューホストの仕様](https://learn.microsoft.com/en-us/windows/win32/shell/preview-handlers)・[ハンドラーの登録方式](https://learn.microsoft.com/en-us/windows/win32/shell/how-to-register-a-preview-handler)
