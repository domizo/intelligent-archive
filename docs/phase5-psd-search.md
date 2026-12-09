# Phase 5　PSDレイヤー検索の技術検証

`experiments/psd_search.py` で、アーカイブ内のPSDの表示レイヤーを日本語や英語の名前で検索できるようにした。命中したレイヤーの名前・グループ階層・番号と、元のPSDのファイルID・BLAKE3・バイト範囲を返す。レイヤー画像を再構成せずに名前を検索する方式を採用した。[設計判断](adr/0024-local-psd-layer-search.md)・[試作コード](../experiments/psd_search.py)

## 順位と原本照合

2026-12-08、macOS 26.6.2 arm64（Apple M3 Max）、CPython 3.11.11、psd-tools 1.27.0、Pillow 13.0.0、SQLite 3.47.1。外部通信を遮断し、合成PSD 3件の11レイヤーで検証した。表示対象9レイヤーに加え、単独で非表示のレイヤー、非表示グループの子、同名レイヤーを含む。別のテキスト原本もアーカイブに格納した。[コーパス生成](../experiments/psd_search_corpus.py)・[実測JSON](../benchmarks/results/phase5-psd-search.json)

| 順位付け | 正解が1位 | 上位3件に正解 | 正解のないクエリで0件 |
|---|---:|---:|---:|
| FTS5レイヤー名検索 | 9/9 | 9/9 | 4/4 |
| アーカイブ掲載順、文書内はレイヤー順 | 1/9 | 2/9 | 0/4 |

正解のあるクエリは英語3件、日本語5件、日英混在1件。レイヤー名「潮騒波形」に2文字の「潮騒」と3文字の「潮騒波」が一致した。正解なしの4件では非表示2条件と、対象外のテキスト・存在しない語がそれぞれ0件になった。全検索結果10行のレイヤー情報と原本参照を検証し、参照先のPSD 3件をCLIで読み出して全バイト一致を確認した。対照を含む原本4件を完全検証し、検索前後のアーカイブのSHA-256が一致した。

最終環境で新しいプロセスを5回起動し、13クエリの一括処理は中央値138 ms（127〜499 ms）だった。アーカイブを開いて索引を作るまでの中央値は85 ms。索引作成後のクエリ時間は各回の中央値が0.017 ms前後、p95が0.094〜0.109 msだった。[5回の計測値](../benchmarks/results/phase5-psd-search.json)

## 安全性と回帰

- 標準PSDの8ビットRGB、1辺4,096 px、1件8 MiB、レイヤー記録128件、グループの深さ12、名前1,024 UTF-8バイトを上限にする。アーカイブは256 MiB・8,192項目、PSD候補32件、候補の原本読み込み合計64 MiBまで。クエリは32件、1件512 UTF-8バイト・32語まで。処理の節目で90秒の経過を検査する。
- 破損したアーカイブや空・上限超過のクエリを拒否した。構造破損や対象外形式3件、容量・寸法超過2件が含まれるアーカイブから正常な1件だけ検索できた。FTS演算子は語句として扱う。合成試料で画素の読み取り・合成、スマートオブジェクトの参照を禁止しても検索できることを確認した。
- Python依存のwheelを公式PyPIのSHA-256と照合した。候補のPillow 12.3.0に掲載済みの脆弱性があったため、修正版13.0.0を使って再実行した。採用した4パッケージの版について、照合時のPyPI JSONに脆弱性情報の掲載は0件だった。[Pillow 13.0.0のリリース記録](https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html)
- Rustの既定61件・全feature 62件、Python SDK 19件が合格した。Rustの各構成で個別起動用のHTTP TLS試験1件を除外した。fmt、既定・全featureのClippy、releaseビルドは合格した。

試作はPSDの名前と階層の検索を扱う。実際のデザインデータ、PSB、レイヤーの描画・画素復号の完全性、レイヤー内のテキストや画像内容での検索、Windows・Linuxでの動作は未評価。

## 再実行

[Python SDKのビルド手順](phase4-python.md#ビルドと再検証)で作成したwheelと依存のwheelを `target/psd-wheelhouse` に用意する。検証したmacOS arm64用のファイル名とSHA-256は証跡に含めた。

```sh
python3.11 -m venv target/psd-venv
psd_python=target/psd-venv/bin/python
"$psd_python" -m pip install --no-index --find-links target/psd-wheelhouse \
  'intelligent-archive==0.1.0' 'psd-tools==1.27.0' \
  'pillow==13.0.0' 'numpy==2.2.6' 'attrs==26.1.0'
cargo build --release --locked --offline -p aiarc-cli
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' \
  "$psd_python" -B tests/phase5/psd_search.py target/release/aiarc \
  --json target/phase5-psd-results.json
```

既存のアーカイブを検索する場合は `"$psd_python" -B experiments/psd_search.py ARCHIVE.aiarc '潮騒' 'Lamp Glow'` を使う。

合成アーカイブと原本、5回の検索結果、環境と依存の照合、回帰結果、ソースのハッシュを保存した。証跡ZIPのSHA-256は `ac95d05120425594b44f836caa18942edae227ed54df4194d1bfddadecbef9c0`。
