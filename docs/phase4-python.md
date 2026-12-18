# Phase 4　Python SDK

仕様書§11.3のPython SDKは、ローカルの `.aiarc` を読み取り専用で開くネイティブ拡張。CPythonプロセスからRustのCoreとIntelligenceを直接使用する。PythonでCLIを起動したり、検索のためにアーカイブを全展開したりする必要はない。[バインディングのソース](../bindings/python/src/lib.rs)・[設計判断](adr/0012-python-sdk.md)

## インストール

macOS arm64、Debian x86_64、Windows x64用のwheelは `target/phase4-python/dist` にある。プロジェクトのルートで、通常のCPython 3.10以降を使って実行する。pipが環境に合うwheelを選ぶ。

```sh
python3 -m venv target/sdk-user
target/sdk-user/bin/python -m pip install --no-index --no-deps \
  --find-links target/phase4-python/dist --only-binary=:all: intelligent-archive==0.1.0
target/sdk-user/bin/python -c 'import intelligent_archive as ia; print(ia.Archive)'
```

WindowsのPowerShellでは次のように実行できる。

```powershell
py -3 -m venv target/sdk-user
.\target\sdk-user\Scripts\python.exe -m pip install --no-index --no-deps --find-links target/phase4-python/dist --only-binary=:all: intelligent-archive==0.1.0
.\target\sdk-user\Scripts\python.exe -c "import intelligent_archive as ia; print(ia.Archive)"
```

## API

| 呼び出し | 動作 |
|---|---|
| `ia.open(path)` | 文字列または `pathlib.Path` でローカルファイルを開き、構造を検証。戻り値は `with` に対応する `Archive`。 |
| `archive.list(prefix=None, after=None, limit=100)` | UTF-8順の `entries` と `next_cursor` を含む辞書。次のページには同じ条件と `after=next_cursor` を渡す。1ページ最大1,000件。 |
| `archive.read(path)` | ファイル全体を `bytes` で返す。最大16 MiB。格納チャンクとファイル全体のダイジェストを検証する。 |
| `archive.read_range(path, offset, length)` | オフセットと長さをバイト単位で指定。参照チャンクを検証して `bytes` を返す。1回最大16 MiB。終端での長さ0は `b""`。 |
| `archive.verify(full=False)` | 通常は開いた時に構造検証されたファイルの同一性を再確認。`full=True` は全原本・格納セクションも検証する。成功時は `None`。 |
| `archive.search(query, ...)` | `mode`、`top_k`、パス・拡張子・サイズの絞り込み、ローカルモデル、`allow_fallback` を指定できる。結果には検索経路・出典ファイル・原本位置が入る。 |
| `archive.close()` | ハンドルを閉じる。再度閉じても安全。閉じた後の利用は `ValueError`。 |

パスが存在しない場合は `FileNotFoundError`、破損や読み取り予算超過は `ValueError`、利用不可の検索方式を明示した場合は `NotImplementedError` が発生する。部分取得・検索の使用例は [利用ガイド](usage.md#python-sdk) に掲載した。

## ビルドと再検証

Rust 1.100.1、Cコンパイラ、Pythonとmaturinを用意する。macOSではXcode Command Line Toolsを使用した。依存取得済みの開発環境では、プロジェクトのルートから次を実行してソース配布物（sdist）を作り、その中身からwheelをビルドできる。

```sh
python3 -m venv target/sdk-build
target/sdk-build/bin/python -m pip install maturin==1.16.0
target/sdk-build/bin/maturin build --release --locked --offline --sdist \
  --manifest-path bindings/python/Cargo.toml --interpreter target/sdk-build/bin/python \
  --out target/phase4-python/dist
```

インストールしたwheelを検証するには、次のコマンドで比較用のCLIを用意する。試験は固定試料と合成アーカイブを使い、Pythonの結果をCLIと原本に照合する。

```sh
cargo build --release --locked --offline --target-dir target/phase4-python/cli \
  -p aiarc-cli --features intelligence
target/sdk-user/bin/python -I tests/phase4/python_sdk.py target/phase4-python/cli/release/aiarc
```

### Windows実機での再実行

Windows向けの比較用CLI・wheelを用意して、Macで専用キットを作成する。この例では、前回のWindows試験と同じ公式CPython 3.13.17 x64組み込み配布物と、MacのCPython 3.15.2が同梱するpip 26.2.2を使う。キット作成時に両方のSHA-256を検査する。[Windows版CLIの準備](phase3-windows.md#windows実機での再実行)・[wheelのビルド](windows.md#windows-x64向けpython-wheel)

```sh
pip_wheel="$(python3.15 -c 'import ensurepip, pathlib; print(pathlib.Path(ensurepip.__file__).with_name("_bundled") / "pip-26.2.2-py3-none-any.whl")')"
python3 tests/windows/sdk_package.py --pip-wheel "$pip_wheel" \
  --wheel target/phase4-python/dist/intelligent_archive-0.1.0-cp310-abi3-win_amd64.whl
```

指定したWindows実機で `target/phase4-python/windows-kit` の `START-SDK.cmd` を実行する。ランチャーは固定NTFS上のユーザー専用作業フォルダーに展開し、同梱のPythonにwheelをインストールする。実行後、同じキットフォルダーの `sdk-…-results.zip` をMacへ戻す。`python3 tests/windows/check_sdk.py <結果ZIPのパス>` で、実行した拡張と配布物の一致、検索結果、Mac側の原本との一致を確認できる。

## macOSでの結果

2026-12-08 JST、macOS 26.6.2 arm64上で、同じ `cp310-abi3-macosx_11_0_arm64` wheelをCPython 3.10・3.12・3.14・3.15の独立した環境へインストールした。5環境で各19項目が合格し、読み込まれた拡張モジュールのSHA-256も一致した。macOS 11.0はビルドの最小OSタグである。[試験コード](../tests/phase4/python_sdk.py)

| CPython | 合格 | 日本語全文検索の中央値・同じハンドル | 毎回開いて検索 |
|---|---:|---:|---:|
| 3.10.11 | 19/19 | 13.38 µs | 330.25 µs |
| 3.12.8 | 19/19 | 14.75 µs | 410.71 µs |
| 3.12.11 | 19/19 | 13.79 µs | 326.67 µs |
| 3.14.10 | 19/19 | 14.25 µs | 333.25 µs |
| 3.15.2 | 19/19 | 13.50 µs | 337.46 µs |

同一プロセス内で8,443,859 Bの合成アーカイブを使って各7回測定した。毎回開くケースには構造検証と検索索引の初期化を含む。ストレージのコールドスタートは測定していない。pyenv版3.12.11環境では標準ライブラリhashlibのBLAKE2読み込み時に警告が出たため、別の3.12.8環境でも同じwheelを再試験した。

英語 `telescope` と日本語 `鉱石の` の全文検索では、CLIと同じファイル・順位・検索経路・原本位置を取得した。位置を `read_range` に渡し、両方でUTF-8原本に一致した。固定Basic・Preview・Intelligenceの3形式、CLIをPATHから外した環境、同じハンドルの並行利用、意味検索とモデル欠落時の明示的な代替、16 MiB境界、破損・開封後の変更の検出も確認した。

## 品質・依存

Rust workspaceのfmt・Clippy・releaseビルドは成功し、テストは既定構成51件、全feature構成52件が合格した。SDKの独立workspaceでもfmt・Clippyを実行。SDKのCargo.lockの95依存を手元のRustSec DB（1,627件）と照合し、該当する既知の脆弱性は0件だった。cargo-denyは4分類とも合格し、推移依存の版重複を5件記録した。

macOS wheelは1,626,139 B、ソース配布物は72,859 B。ソース配布物からオフラインでrelease wheelを再ビルドし、9つの公開呼び出しの型スタブと実装のシグネチャを照合した。macOS拡張の動的リンク先はAppleのシステムライブラリとフレームワークで、wheelにはPythonの追加実行時パッケージ依存がない。

## Linuxでの結果と適用範囲

同じMacのDocker Desktopに保存されていたDebian Bookworm x86_64イメージを使用した。ネットワークを無効にした非rootコンテナ内でLinux用wheelと比較用CLIをソースからビルドし、CPython 3.11.2の新しい仮想環境にインストールした。適用される18項目がすべて合格した。macOS固有の英語EmbeddingはmacOSで検証し、Linuxではモデル欠落時の明示的なフォールバックを確認した。合成アーカイブのSHA-256は両OSで一致した。

Linux wheelのタグは `cp310-abi3-linux_x86_64`。glibc 2.36のこのローカル環境で検証した。広範なLinux配布向けのmanylinux互換性とフリースレッド版CPythonは未検証。SDKの `open` はローカルファイル用で、HTTP RangeアクセスにはPhase 4のCLIを利用できる。[HTTP Rangeの実行例](usage.md#http-rangeでの一覧部分読み込み検索)

## Windows実機での結果

2026-12-08 10:29 JST、Windows 11 x64（ビルド22631）の固定NTFS上で、CPython 3.13.17にpip 26.2.2でwheelをオフラインインストールした。Windowsで適用するSDK共通試験は **18/18件合格**。インストール先から実際にロードした `.pyd` のSHA-256が配布物内のバイナリと一致した。Windowsで実行したPythonは組み込み配布の3.13.17 x64で、wheelの安定ABIタグは `cp310-abi3-win_amd64`。

| Mac作成アーカイブの検索語 | Windows SDKの1位 | 全文検索の経路 | 原本との照合 |
|---|---|---|---|
| `dog` | `animals.txt` | `fts5_unicode61` | `read_range` の34 BがMac原本と一致 |
| `鉱石の` | `ja.md` | `fts5_trigram` | `read_range` の49 BがMac原本と一致 |

検索応答は両言語ともMac版CLIと一致した。`apple-word-en` の意味検索はモデル欠落時に `NotImplementedError` を返し、明示的にフォールバックを許可した場合のみ全文検索で `animals.txt` を取得できた。共通試験には固定3形式、範囲・ページング・並行読み取り、16 MiB境界、破損と開封後変更の検出を含む。

Windowsで作った8,443,851 Bの合成アーカイブで日本語全文検索を各7回測定した。ウォームアップ後の中央値は、開いたハンドルの再利用で **19.20 µs**、毎回開いて検索して閉じる場合は **522.00 µs**。Macとの原本照合には共通の49,811 Bのアーカイブを使用した。

wheelは1,725,529 B、SHA-256は `e0b71009166c874510aa92f510fff99d347fbc64f441d575356e224e124d7833`。保管した証跡ZIPのSHA-256は `2677cfa9aaab9b432f52e20dba79c9159e9f3f1c0bdc8f6520b0d8fcb536a235`。リポジトリのルートで次を実行すると、保存済みの証跡だけで再照合できる。

```sh
python3 tests/windows/check_sdk.py --evidence docs/internal/evidence/phase4-python-windows-2026-12-08.zip
```
