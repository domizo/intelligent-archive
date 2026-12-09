# Phase 4　Lanceとのローカル入出力

画像とテキストの原本、UTF-8セグメント、格納済みEmbedding、元のアーカイブ内でのバイト範囲を3つのLanceテーブルで受け渡す。取り込みではLanceのデータから新しい `.aiarc` を作る。Coreで原本を梱包し、既存のIntelligence抽出器でテキストを再生成して、セグメントの内容と位置を照合してからEmbeddingを登録する。[設計判断](adr/0015-lance-exchange.md)・[Lance SDKの読み書き](https://lance.org/guide/read_and_write/)

## テーブル

| テーブル | データ |
|---|---|
| `originals.lance` | 画像とテキストのバイト列、種類、パス、転送元のファイルID、BLAKE3、原本全体のバイト範囲 |
| `segments.lance` | UTF-8本文、ファイルIDとセグメントID、抽出器ID・版、原本内のバイト範囲 |
| `embeddings.lance` | セグメントID、モデルの次元に合わせた固定長float32ベクトル |

locatorは0始まりの半開区間 `[start, end)`。転送元と取り込み後でファイルIDが変わる場合は、パスと原本のダイジェスト、セグメントのバイト範囲を照合して対応付ける。`bundle.json` にスキーマ版、テーブルごとの行数、モデル記述子を記録する。モデル記述子には識別子、改版、次元、前処理、距離、正規化を含める。

この検証の対象はPNG・JPEGとUTF-8のテキスト、および既存のIntelligence索引のセグメントと格納済みEmbedding。Lanceテーブルはストレージ版2.1の新規データセットを使う。原本は最大1,024ファイル、1件16 MiB、合計64 MiB、Lance束の格納ファイル合計は128 MiBまで。運用時は検証用ツールが作成したローカルの束を扱う。空ディレクトリー、POSIXモード・時刻、Preview、要約、対応外のファイルは対象外である。

## ローカルでの再実行

Python 3.12とRustを用意し、リポジトリのルートで実行する。LanceとArrowは検証専用の仮想環境に入る。

```sh
python3.12 -m venv target/phase4-lance/venv
target/phase4-lance/venv/bin/python -m pip install -r experiments/lance/requirements.txt
cargo build --locked --release --target-dir target/phase4-lance/build -p aiarc-cli --features intelligence
cargo build --locked --release --target-dir target/phase4-lance/build -p aiarc-intelligence --example aiarc_lance_context

target/phase4-lance/venv/bin/python tests/phase4/lance_exchange.py \
  target/phase4-lance/build/release/aiarc \
  target/phase4-lance/build/release/examples/aiarc_lance_context \
  --workdir target/phase4-lance/recheck
```

この試験はmacOSの `apple-word-en` モデルと、ローカルの画像変換コマンドで作る合成PNG・JPEGを使用する。依存を入れた後はエクスポートとインポートをローカルだけで実行できる。

既存のアーカイブを使う場合は、入力にアーカイブかLance束のパスを指定する。`export` は新規ディレクトリー、`import` は新規アーカイブを作成する。

```sh
aiarc_bin=target/phase4-lance/build/release/aiarc
context_bin=target/phase4-lance/build/release/examples/aiarc_lance_context
python_bin=target/phase4-lance/venv/bin/python
"$python_bin" experiments/lance/exchange.py --aiarc "$aiarc_bin" --context "$context_bin" \
  export source.aiarc target/phase4-lance/dataset
"$python_bin" experiments/lance/exchange.py --aiarc "$aiarc_bin" --context "$context_bin" \
  import target/phase4-lance/dataset target/phase4-lance/imported.aiarc
"$aiarc_bin" verify target/phase4-lance/imported.aiarc --full --json
```

## 原本と取り込み結果の照合

2026-12-08 JST、macOS 26.6.2 arm64上のCPython 3.12.8・PyLance 15.0.0・PyArrow 26.0.1で、統合試験 **11/11件が合格**した。別のLance SDK読み取りで列型と行数を確認し、元アーカイブを別名へ移動した状態でLanceの束から新しいアーカイブを作った。取り込み後の `verify --full` は成功した。

| 原本 | バイト数 | 元のファイルID → 復元後 |
|---|---:|---:|
| `images/checker.png` | 86 | 3 → 2 |
| `images/地図.jpg` | 878 | 4 → 3 |
| `texts/animals.txt` | 2,652 | 6 → 5 |
| `texts/empty.txt` | 0 | 7 → 6 |
| `texts/星空.md` | 3,218 | 8 → 7 |
| 合計 | 6,834 | 5件 |

元のファイル、Lanceの原本列、復元後にCLIで読み取ったバイト列がそれぞれ一致し、元と復元後のBLAKE3も一致した。テキスト5セグメントはすべて原本の該当バイト範囲と一致した。途中から始まる範囲には英語の `[1772, 2652)` と日本語の `[1760, 3218)` がある。対応外の合成BIN 1件を除外したためファイルIDは再採番された。

ローカルモデル `apple-word-en` で生成した300次元Embedding 2件は、元アーカイブ、Lance、取り込み後の3地点でfloat32の計2,400 Bが一致した。再構成した索引では英語 `dog`、日本語 `銀河観測`、意味検索 `puppy` の1位と検索経路が元と一致した。索引を持たないBasic固定試料も別に往復させ、原本 `hello\n` の6 Bと完全検証を確認した。

元アーカイブは71,623 B、Lance束は24,832 B、復元アーカイブは71,526 Bだった。今回の再実行1回では、起動とファイル操作を含め、書き出し179.72 ms、取り込み186.77 ms。いずれも小規模な合成試料での単発値である。

検索経路と原本5件のハッシュ、照合した範囲、Lanceの実物と復元アーカイブを証跡に収録した。証跡ZIPのSHA-256は `329161b79092e6ece60b3c7adc23ff7aa3343dce03d9179118b76d629a5d1529`。

## 拒否条件と依存

原本のダイジェスト・バイト列、原本全体の範囲、セグメントの範囲・本文、Embeddingの正規化、範囲外に出るパスを個別に変更し、いずれも出力が作成されないことを確認した。既存アーカイブとLance束を保護し、同じ名前への2プロセスの同時エクスポートでは1件のみ公開した。

読み込み前にローカルの物理ディレクトリー、格納版、表スキーマ、外部ベース、データファイル参照と行数を確認する。Arrowバッチを順に読み、累積サイズを検査してからPythonの行へ変換する。Lanceネイティブ実装が単一バッチを解凍する際の事前メモリ上限は検証範囲に含めていない。

macOSのRust workspaceはfmt、全featureのClippy、releaseビルドが成功し、既定構成のテスト51件が合格した。別起動のHTTP TLSテスト1件は対象外。Rustのロックファイルと、OSVのPyPI公開情報で照合した検証用の12依存に該当アドバイザリはなかった。Basic CLIの依存ツリーにはLanceとArrowが含まれない。[OSVの公開照合API](https://google.github.io/osv.dev/post-v1-querybatch/)

Lanceの往復を実機で検証した環境はmacOS arm64。Linux・Windows、外部で作成されたデータセットとの相互運用、大規模コーパスでの性能は未検証である。
