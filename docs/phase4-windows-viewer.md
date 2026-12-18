# Phase 4　Windows用アーカイブビューアー

Windows x64のローカルディスク上の `.aiarc` を閲覧する。読み取り処理は既存のRust Core、画面は.NET FrameworkのWindows Formsを使う。[Windowsアプリのソース](../apps/windows)・[GUIとプレビュー方式の選定](adr/0013-windows-viewer.md)

## 使い方

1. `IntelligentArchive.exe` と `aiarc_ffi.dll` の2ファイルを同じローカルフォルダーに配置する。
2. EXEを起動し「開く…」（Ctrl+O）でアーカイブを選ぶ。コマンドラインからは `IntelligentArchive.exe "C:\Archives\example.aiarc"` のように、アーカイブを1件指定できる。
3. ファイル一覧は1ページ100件で、前後に移動できる。Ctrl+Fでパスの絞り込み欄に移動し、入力してEnterを押す。絞り込みの対象はアーカイブ内のパス。
4. 行を選ぶと右側に埋め込みプレビューが表示される。テキストは最大4,096 Bのプレーンテキスト、画像は長辺128 pxまでのPNG。JPEGから生成されたサムネイルもアーカイブにはPNGとして格納される。Basicでは一覧を閲覧できる。

## ソースからのビルド

Macに `x86_64-pc-windows-gnullvm` のRustターゲットとLLVM-MinGWを用意し、プロジェクトのルートで以下を実行する。[クロスビルド環境](windows.md#クロスビルド)

```sh
./script/build_windows_reader.sh
```

生成した `target/phase4-windows/dist/aiarc_ffi.dll` と、`apps/windows` の `Viewer.cs`、`ArchiveReader.cs`、`build-viewer.cmd` をWindowsの同じビルド用フォルダーに置く。`build-viewer.cmd` を実行すると64ビットの.NET Frameworkコンパイラが `IntelligentArchive.exe` を作成する。起動に必要なファイルはEXEとDLLの2つ。

## Windows実機での結果

2026-12-08 10:40 JST、Windows 11 x64（ビルド22631）の固定NTFS上でビューアーをビルドした。独立したテストプログラムが実際のウィンドウを操作した結果、**10/10件合格**。ファイルを開くダイアログ、一覧、表示された本文、描画されたサムネイルを検査した。画像試料では描画結果に合成原画の太陽と丘の色が現れることも確認した。[テストコード](../tests/windows/ViewerChecks.cs)

| 操作 | 実機での観測 |
|---|---|
| ① Macの日本語試料を引数で開く | `スケッチ.txt` の1行が一覧に現れ、「スケッチノート」から始まる本文2行が一致。 |
| ②「開く…」で別の試料へ切り替える | Windows標準ダイアログで選んだ画像付きアーカイブに切り替わった。 |
| ③ 画像を表示、④ 別の行を選ぶ | 風景のサムネイルを128×64 pxで描画。テキストの行を選ぶとその抜粋に切り替わった。 |
| ⑤ ページを往復、⑥ パスを絞り込む | 128件を100件と28件で表示。`note-112` で `note-112.txt` の1件に絞り込めた。 |
| ⑦ Basic、⑧ プレビュー破損 | Basicは一覧とプレビューなしの表示。埋め込みデータを破損させた試料では一覧が残り、プレビューだけがエラーになった。 |
| ⑨ 空、⑩ 不正ヘッダー | 空は0件の一覧。不正なヘッダーではエラーが表示され、一覧に項目は現れなかった。 |

初回はテストによるファイル名欄の操作でタイムアウトした。ファイル名欄を特定して絶対パスを確認し、Enterで開くようテストを修正した後、全件を再実行した。Macでは返却されたEXEのPE形式・対象CPU、2枚のPNGの寸法、EXE・DLL・画像のハッシュと試験ログを照合した。ビューアーの対応を実機で確認したOSは上記の1環境。エクスプローラーのプレビューウィンドウは方式検討までで、実装・検証した表示先はアプリ内である。

MacのRust workspaceはfmt、全featureのClippy、releaseビルドが成功し、既定構成のテスト51件が合格した。別のローカルTLS環境で実行するHTTPテスト1件は今回の対象外。

## 検証の再実行

保存済みの証跡は、Windowsに再接続せずに照合できる。

```sh
python3 tests/windows/check_viewer.py --evidence docs/internal/evidence/phase4-windows-viewer-2026-12-08.zip
```

実機で新しく測るときはDLLをビルドし、MacのFinder試料と、前回のWindows SDK試験で使ったCPython 3.13.17 x64組み込み配布物を用意する。`python3 tests/windows/viewer_package.py` が入力ハッシュを検査して専用キットを作る。指定PCで `target/phase4-windows/windows-kit/START-VIEWER.cmd` を起動し、同じフォルダーに戻った結果ZIPを `python3 tests/windows/check_viewer.py <返却ZIP>` に渡す。[Finder試料の再生成手順](phase2.md#ビルド配置再検証)・[キット作成](../tests/windows/viewer_package.py)

| ローカル成果物 | SHA-256 |
|---|---|
| 起動用ZIP `target/phase4-windows/IntelligentArchive-windows-x64.zip`（1,086,695 B） | `2480fdb960807299059e22a05a4938725479e5c35b7a15f35d2fb3e3a419e46c` |
| `IntelligentArchive.exe`（Windows実機でビルド） | `bca20e6525b1358b41aa228cd6730e11e997d1cd19ede47ef7796bf1b34b47be` |
| `aiarc_ffi.dll`（MacでWindows x64向けにビルド） | `ad4ef8518b333232abc56e42a0834938f2b56e218dae833cf7468fa53a095e2e` |
| 保管した検証証跡ZIP | `e557bbbcce2934d026ed40c3c81e2808c33774e1905ba8c31d90548745e5e93d` |
