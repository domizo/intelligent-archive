# Phase 5　DwarFS Readerの読み取り互換

`aiarc-dwarfs` はDwarFSアーカイブを直接開き、`list` で一覧、`read` で指定範囲の原本バイト、`verify` で上流の完全検証を提供する。DwarFS 0.15.10のReader APIを使用し、入力はファイル記述子に固定して `pread` する。試作は独立したC++23コマンドとしてビルドする。[実装](../experiments/dwarfs-reader/main.cpp)・[設計判断](adr/0026-dwarfs-reader-api.md)

## 相互運用の検証

2026-12-08、macOS 26.6.2 arm64（Apple M3 Max、APFS）、Apple Clang 21、DwarFS 0.15.10で実行した。外部通信を遮断し、公式 `mkdwarfs` で形式2.5、64 KiBブロックの合成試料を作った。固定時刻・所有者で独立に2回生成した通常試料はアーカイブ全体のSHA-256が一致した。[試料生成](../tests/phase5/dwarfs_corpus.py)・[実測JSON](../benchmarks/results/phase5-dwarfs-reader.json)

| 確認項目 | 結果 |
|---|---|
| 一覧 | 日本語・空白を含む入れ子、空ファイル、空ディレクトリーを含む計9項目が一致 |
| 原本 | 6ファイルの全バイトが合成元と一致し、公式 `dwarfsck` のSHA-256も一致 |
| 範囲 | ブロックをまたぐ読み込み、EOF直前、EOFで長さ0など5条件が一致。16 MiBちょうどと、その先の1バイトを読めた。ファイル内に収まる16 MiB＋1バイトは拒否 |
| 特殊ファイル | シンボリックリンクとFIFOのデータ読み取りを拒否。ハードリンクは同じinodeを指す別名として32バイトを照合 |
| 破損 | 破損ブロックの読み込みと、試作・公式ツール双方の完全検証が失敗。破損箇所から離れた範囲は原本と一致 |
| 入力拒否 | 切断・誤形式・256 MiB超のイメージ、通常ファイル以外のイメージ、絶対・親パス、負数・範囲外のoffset/lengthを拒否し、標準出力は空 |

最終試験の5範囲は、プロセス起動込みで中央値37.8 ms（36.9〜38.5 ms）だった。試験後の通常試料と合成原本のSHA-256は開始時と一致した。同じDwarFS試料に `.aiarc` の拡張子を付けた場合も、通常の `aiarc list` は形式エラーを返した。

C++リリース版は `-Wall -Wextra -Werror` でビルドした。C++アダプター部分にAddressSanitizer・UndefinedBehaviorSanitizerを有効にした版でも、同じ統合試験に合格した。既存のRust workspaceはfmt、Clippy、releaseビルドと、既定61件・全機能62件の試験が合格した。各構成で個別起動用のHTTP TLS試験1件を除外した。Rust workspaceの312依存をローカルRustSec DBと照合し、該当は0件だった。

## 対応範囲と再実行

イメージの上限は256 MiB、論理容量は8 GiB、登録項目は8,192件、論理ブロックと1回の範囲出力は各16 MiB。パス深さ128、1パス4,096バイト、一覧のパス合計4 MiBに制限する。論理容量・ブロック・登録件数は上流Readerがメタデータを開いた後に検査する。16 MiBのブロックキャッシュ設定はキャッシュの予算であり、プロセス全体のメモリ使用量の計測は今後の対象。

macOS arm64の2.5形式の試料で確認した。Linux・Windows、別のDwarFS形式世代、アーカイブ作成や変換、配布用の依存一覧とライセンス表示は未検証。試作の実行には既存のDwarFS共有ライブラリが必要で、公式ツールは検証時に使う。[上流バージョン](https://github.com/mhx/dwarfs/releases/tag/v0.15.10)

検証に使ったDwarFS 0.15.10のarm64 Tahoe bottle、Boostのヘッダー、nlohmann/json 3.12.0のヘッダーを用意する。検証スクリプトはPython 3.11で実行した。以下は今回のローカル作業領域にあるヘッダーと共有ライブラリを使う例。

```sh
source .local-ia/dwarfs/env
clang++ -std=c++23 -O2 -Wall -Wextra -Werror -mmacosx-version-min=26.0 \
  -isystem target/phase5-dwarfs/api/include experiments/dwarfs-reader/main.cpp \
  .local-ia/dwarfs/lib/libdwarfs_reader.0.15.10.dylib \
  .local-ia/dwarfs/lib/libdwarfs_common.0.15.10.dylib \
  .local-ia/dwarfs/lib/libdwarfs_decompressor.0.15.10.dylib \
  -Wl,-rpath,"$PWD/.local-ia/dwarfs/lib" -o target/phase5-dwarfs/aiarc-dwarfs
export DWARFS_TEST_LIBRARY_PATH="$DYLD_LIBRARY_PATH"
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' \
  python3 -B tests/phase5/dwarfs_reader.py \
  target/phase5-dwarfs/aiarc-dwarfs .local-ia/dwarfs --json target/phase5-dwarfs-results.json
```

通常の読み取りでは `target/phase5-dwarfs/aiarc-dwarfs read sample.dwarfs '資料/設計 メモ/相互運用.txt' 0 10` のようにパスとバイト範囲を指定する。

試験した合成アーカイブ、原本manifest、公式ツールの検査結果、Sanitizer付き試験、依存とソースのハッシュを保存した。証跡ZIPのSHA-256は `d01c674bb65c216f1943c1ff50a35c7888fd39238fa3f59c30ae3e441212621e`。
