# ADR 0027　ZIPとBasicの変換にPython標準ライブラリとCore CLIを使う

2026-12-08採用。§12.3のZIP入出力は独立した `experiments/zip_exchange.py` の `import` と `export` で提供する。ZIPの一覧と書き出しにPythonの `zipfile`、Deflateの展開とCRC照合に `zlib` を使う。Basic 0.1の作成・原本の検証・展開は既存のCore CLIへ委ねる。[Python zipfile](https://docs.python.org/3.11/library/zipfile.html)・[ZIP APPNOTE](https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT)

ZIP入力ではセントラルディレクトリーを開く前にZIP32の末尾レコードとバイト範囲を検査する。各項目について中央とローカルのヘッダー、必要に応じてデータ記述子を照合する。Deflateは展開長とCRCに加え、終端と余分な入力の有無を調べる。パスの前方・親参照と特殊ファイルを拒否し、明示された名前と暗黙の親の両方を正規化・大文字小文字の衝突検査の対象にする。UTF-8フラグのない名前は既定でASCIIを使い、既知の生成元には文字コードを明示できる。

読み取り元のファイル記述子を固定し、Coreへの引き渡しにもその記述子を使う。変換は専用の一時領域で行い、ZIPから作ったBasicのパスとサイズは予定した目録と照合する。Basicからは固定した入力から取得した目録のパスとCoreが復元した原本を使う。出力の親をディレクトリー記述子として固定し、同期した一時ファイルをハードリンクで新規公開する。名前の再検査とハードリンクの上書き不可の動作で、親の差し替えや同時出力を扱う。[検証と再実行](../phase5-zip-exchange.md)
