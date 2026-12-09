# 性能測定の再現

`run.py` はローカルの一時ディレクトリに同じ合成データを作り、完了時に入力・アーカイブ・復元物を削除する。外部アーカイブを渡すインターフェースはない。測定用のPython環境とSQLiteはRust製品の依存関係に含まれない。

## 実行手順

POSIX環境、Python 3.10、Info-ZIPの`zip` / `unzip`、`bsdtar`、`zstd`を使用した。原本復元検証には本番Rust crateとは別のPython BLAKE3実装を使う。macOSで測定済み。コマンドはプロジェクトルートから実行する。以下の`.venv`は任意の実験専用ディレクトリに変更できる。

```sh
python3.10 -m venv .venv
. .venv/bin/activate
python -m pip install -r experiments/requirements.txt
python -m unittest discover -s experiments -v
python -m benchmarks.components --output benchmarks/results/components.json
python -m benchmarks.run p0 --output benchmarks/results/p0.json
cargo build --locked --release -p aiarc-cli
cargo build --locked --release -p aiarc-core --example io_probe
python -m benchmarks.run p1 --aiarc target/release/aiarc --probe target/release/examples/io_probe --output benchmarks/results/p1.json
python -m benchmarks.matched --aiarc target/release/aiarc --output benchmarks/results/matched.json
```

`python experiments/corpus.py NEW_DIRECTORY` は同じB01–B06を別途生成する。PoCのSQLiteは実験中のみ生成し、`.aiarc-poc`を使う。B07の規模検証は一回の復元で一時領域を約100 GB使用する。`scale.py`は108 GBの空き容量を確認する。

```sh
python -m benchmarks.scale --aiarc target/release/aiarc --output benchmarks/results/b07.json
```

実験用の依存関係について、PyPIのバージョン別公開情報を確認するには、測定に使ったバージョンの仮想環境で次を実行する。問い合わせには公開パッケージの名前とバージョンだけを使用する。

```sh
python experiments/dependency_check.py --output benchmarks/results/poc-dependencies.json
```

## 測定条件

### 小ファイル展開の比較

このMacでは同じAPFSボリューム上の作業先を使い、R06で保存した旧版と改善版のreleaseを次のコマンドで比較した。プロジェクトルートで測定用Python環境を有効にし、未使用のJSON出力名を指定する。

```sh
python -m benchmarks.small_file_extract --old target/r06/macos/aiarc --new target/release/aiarc --work target/small-file-extract --filesystem APFS --repeats 6 --output target/small-file-extract/repeat.json
```

計測対象のアーカイブは旧版で一度作る。各試行では新規の展開先を用意し、原本との照合・後片付けを計時の外で行う。B01、B01–B06合算、B02のコーパスは初回のPhase 1測定の指紋とも照合する。 [計測結果](results/small-file-extract.json)

### ZIP比2倍の検証

直前のリリースはAPFSの同期改善を含む版（SHA-256先頭 `86d1cddd`）。同じMacのプロジェクトルートで測定用Python環境を有効にして実行する。次のコマンドは4ラウンド×6試行の終了時に新規JSONを保存する。

```sh
python -m benchmarks.extract_rounds --baseline target/small-file-extract/aiarc-after --candidate after=target/release/aiarc --datasets combined B01 B02 --work target/extract-2x/measurement --filesystem APFS --rounds 4 --repeats 6 --output target/extract-2x/measurement/repeat.json
```

コーパス生成・復元照合・計時は前回の測定コードを共用する。各ラウンドで1回のウォームアップの後、3方式の順序を巡回し、ラウンド間で反転する。合算の判定には同じ正式測定内の「ZIPの全24試行の中央値 ÷ 今回版の全24試行の中央値」を使う。 [正式測定の記録](results/parallel-extract.json)

### Phase 0・1の基準測定

- 2026-12-08、macOS 26.6.2 arm64、Apple M3 Max（12P + 4E）、128 GB RAM、ローカルAPFS。OSページキャッシュを破棄せず反復した。結果はwarm相当。B01–B06の最終P1基準比較はB07の全復元・照合と一時領域解放後に実行した。専有ベンチマークホストではない。
- `seed=77331`、ファイルのmtimeを2000-01-01 UTCに固定。各セットの件数・論理長・パスとBLAKE3のmanifest digestをJSONに保存する。未許諾の外部資料は一切用いない。B03はJSONLとZIPに格納したXML、B04は実際にPNGエンコードした疑似乱数画像、B05はOBJとプロンプトとPNG。
- 各方式・データごとに5回。試行順を巡回し、個別のwall time、CPU（user + system）、peak RSSを`wait4`で計測した。子プロセスの起動と出力I/Oを含む。RSSはOSが子プロセスに報告した最大常駐量で、同時に動くプロセスのRSS合計ではない。PoCのpackはライブラリ読み込み済みのforkから測る。`p0.json`は設定選定時の記録、`p0-recheck.json`はPoCの排他的公開を追加し7-Zipも導入した後の再検証（B07同時実行）である。zipはInfo-ZIP 3.0の既定Deflate、tarはbsdtar 3.5.3とzstd CLI 1.6.0、`-T1 -3`。AIARCはreleaseビルドのBasic balanced。圧縮・復元の並列ワーカー数は1。tarとzstdはパイプで同時に動作する。
- `pack`に別操作のfull verifyまたは比較用の全件hashは含まない。AIARCに組み込んだ原本hash、重複確認、flush/syncと再open・構造検証は計時対象。`extract`には各製品の既定処理を含む。AIARCは原本digestを確認し、プライベートなステージングと同期・新規公開を行う。ZIPとtarの既定展開には同一の永続化コストは課していない。
- `verify`は各ツールの検査。AIARCは全原本とチャンク、ZIPは全メンバーCRC、tar.zstはZstdフレームchecksum。全方式で個別に復元した全パス、空ディレクトリ、サイズ、BLAKE3を照合する。独立した照合は各ツールの実行時間に含まない。`read_file`は各データセットで最長のファイルを選び、それぞれ全量を比較した。
- `run.py`で32回行う4 KiBランダム読込は`seed=77332`。各CLI操作は新しいプロセスでファイルへ書き、同じ入力のsliceと照合する。Rustの`io_probe`が独立に同じ位置を計測し、取得bytesのBLAKE3をCLIと比較する。最初のopenでDATAと重なる読込がなく、listで追加readがないことを確認する。範囲読み込みは対象chunkを実際に読み込んだ`ReadAt`要求から格納長・元長を集計し、同じReaderでの2回目の結果も検証する。OSやSSD内部のブロックI/Oは別途計測していない。
- `matched.py`ではZIP 1/6/9とtar.zst 1/3/5/6/7/8/9/12/15/17/19の各設定とAIARC balancedを3回ずつ比較する。比較対象は測定前に定めた±10%の帯域。各試行で元の全ファイルを照合する。B07はスケールと正しさを試す1回の検査で、速度分布を推定しない。
- `compression_ratio = logical/archive`、`saving = 1−archive/logical`。スループットの単位はMiB/s（論理バイトを分子とする）。ランダム読込p95は32件のnearest-rank。Basicのindex/previewサイズ、リモート転送と要求数は0。検索・AIに関する数値は今回の対象外。

## 基準コマンド

`S`は入力、`A`は新規アーカイブ、`D`は新規復元先。ZIP/tarのpack時のカレントディレクトリは`S`。`COPYFILE_DISABLE=1`、`TZ=UTC`。

| 方式 | 作成 | 一覧 / 検査 | 復元 |
|---|---|---|---|
| ZIP | `zip -q -X -r A .` | `unzip -Z1 A` / `unzip -tq A` | `unzip -qq A -d D` |
| tar.zst | `tar --use-compress-program 'zstd -q -T1 -3' -cf A .` | `tar --use-compress-program 'zstd -q -d' -tf A` / `zstd -qt A` | `tar --use-compress-program 'zstd -q -d' -xf A -C D` |
| 7-Zip | `7zz a -t7z -mmt=1 -mx=5 A.7z .` | `7zz l A.7z` / `7zz t A.7z` | `7zz x A.7z -oD` |
| Basic | `aiarc pack S --output A --compression balanced` | `aiarc list A --limit 1000 --json` / `aiarc verify A --full` | `aiarc extract A --output D` |

7-Zipはarm64 TahoeのHomebrew公式Bottle（26.06_1）を開発用の一時領域に展開し、`libexec/7zz`をPATHへ追加して比較した。Bottle SHA-256は`634f2c2ddeb348c0ed2780aa584ac3ee8d95b587f8abcc47ec5adec4860b733a`。`run.py`は`7zz`を検出すると自動で比較に追加する。製品には同梱しない。[Homebrew公式Bottle情報](https://formulae.brew.sh/api/formula/sevenzip.json)

DwarFSの単独実行手順と同じB01–B06での測定は[比較報告](../docs/dwarfs.md)を参照。dotRAGのmacOSバイナリは公開されている。公式の`rag pack`はテキスト抽出とONNX埋め込み生成を含み、初回にモデルを取得する。今回のBasicと同等の機能構成およびベンチマークでのバイナリ利用条件を確認できず、測定対象外とした。[dotRAG公式説明](https://dotrag.com/)

SQLiteとSQLARの役割の差、およびP1設定選定は[ADR 0001](../docs/adr/0001-chunking.md)に記録した。

Phase 3のプロファイル別の容量・作成時間、根拠付き検索の時間、日本語トークナイザーとベクトル／ANNの比較は[測定条件と再現手順](phase3.md)・[生データ](results/phase3.json)に記録した。

Phase 5の小ファイルの辞書・solid block・配置順の比較は、同じ原本の格納量と1ファイル読み込み時の増幅率を個別に測った。[測定条件と再現手順](../docs/phase5-small-files.md#再測定)・[測定結果JSON](results/phase5-small-files.json)
