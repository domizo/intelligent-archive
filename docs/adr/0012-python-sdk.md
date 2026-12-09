# ADR 0012　ローカルReaderのPythonバインディング

採用日 2026-12-08。対象は仕様書§11.3のPython SDK。

## 配置と配布

PyO3で `ArchiveReader<LocalFile>` をPythonの `Archive` として公開し、maturinでwheelとソース配布物を作る。Python用Cargo workspaceとロックファイルは `bindings/python` に置く。CLI・macOSアプリ・既存のオフラインビルドは、PythonインタープリターやPython開発用ライブラリを必要とせずにビルドできる。

Python 3.10以降の通常のCPython向けに `abi3-py310` を選んだ。これにより同一OS・CPU向けのwheelを複数のPythonマイナー版で共有できる。Python側の実行時依存は標準ライブラリだけとし、Rustのローカルモデルは呼び出し側が指定した検索で使う。[PyO3の配布ガイド](https://pyo3.rs/main/building-and-distribution.html)・[maturinのABI対応](https://www.maturin.rs/bindings.html)

Windows x64用wheelも同じソース配布物から作る。CLIで使用したLLVM-MinGWとPyO3の安定ABIで `python3.dll` にリンクし、ビルドマシンのユーザー名やホームディレクトリが入らないようにソースの展開先とコンパイラのパス表記を指定する。配布物の静的検査と、インストールされた拡張を使うWindows実機試験をそれぞれ記録する。[Windows用のビルド手順](../windows.md#windows-x64向けpython-wheel)

## ハンドル・検索・検証

`open` はファイルを一度開き、Coreの構造検証を行う。開いたハンドルを維持して同一性を確認する。属性検索はメタデータから処理し、本文検索では必要になった時点でSQLite索引を読み、同じハンドルの次の検索にも再利用する。一覧のJSONスキーマとローカルモデルの選択条件をCLIと共有する。SDK側はSerdeの構造をPythonの辞書・リストに変換する。

Rust側のI/O、検索、全件検証はGILを解放して実行する。コンテキストマネージャーと `close()` でファイルと索引を解放できる。進行中の操作は取得済みの参照で完了し、`close()` 後の新規操作は例外になる。

`read` はファイル全体のダイジェスト、`read_range` は読み込んだチャンクを検証する。Pythonが一度に保持する結果を抑えるため、どちらも返す原本は最大16 MiBとし、大きなファイルを扱う呼び出し側はオフセットを進めて読む。検索結果には派生本文と原本バイト位置を併記する。ファイル形式と原本の整合性判定はCoreが管理する。
