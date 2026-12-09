# Phase 5　3D形状検索の技術検証

ローカルのOBJをクエリにして、アーカイブ内の形状が似たモデルを探す `experiments/mesh_search.py` を追加した。既存のPython SDKで検証したアーカイブの原本をBlenderのOBJインポーターで読み、表面を4,096点サンプリングして41次元の特徴量を作る。上位5件に距離と、元のファイルID・パス・BLAKE3・バイト範囲を返す。[設計判断](adr/0023-local-mesh-similarity.md)・[試作コード](../experiments/mesh_search.py)

## 順位と原本照合

2026-12-08、macOS 26.6.2 arm64（Apple M3 Max）、CPython 3.11.11、Blender 4.4.3、Rust 1.100.1。外部通信を禁止した環境で、直方体・球・円錐・円柱・トーラスから各3件の参照モデルと各3件の別個体のクエリを生成した。クエリには回転・平行移動・一様拡大縮小を加え、参照モデルと同じ種類なら正解とした。別々に生成したコーパスは全バイト一致した。[コーパス生成](../experiments/mesh_search_corpus.py)・[実測JSON](../benchmarks/results/phase5-mesh-search.json)

| 順位付け | 1位が同じ形状の種類 | 上位3件に同じ形状の種類を含む |
|---|---:|---:|
| 表面の形状特徴量 | 15/15 | 15/15 |
| アーカイブ掲載順 | 3/15 | 9/15 |

同じ四面体を90度回転し、3倍に拡大して移動した別試験では、変換前後のL2距離が `3.66×10⁻¹⁴`、形状を変えた対照との距離が `0.155` だった。合成アーカイブの原本16件（OBJ 15件とテキスト1件）をCLIで完全検証し、検索結果が参照したOBJ 15件のバイト範囲を元のファイルと照合した。検索前後のアーカイブのSHA-256は一致した。

最終試験の一括15クエリは起動を含め620 ms。参照15件とクエリ15件の読み込み・特徴量生成まで582 ms、特徴量が揃った後の順位付けは中央値0.0062 ms、p95は0.026 msだった。

## 入力範囲と回帰

- 頂点 `v` と正の頂点番号3個を指定した三角形 `f` を扱う。OBJは1件4 MiB、頂点・三角形は各5万、参照候補・クエリは各32件まで。アーカイブは256 MiB・8,192項目、候補読み込みは合計64 MiBを上限とする。全体の経過は処理の節目で90秒に制限し、Blenderにも残り時間を渡す。
- 不正なOBJ、外部材質を指定する `mtllib`、シンボリックリンクのクエリ、クエリ件数超過、切断したアーカイブを拒否し、部分結果を出さなかった。正常、破損、面積ゼロ、容量超過の4候補が混在する場合は、正常な1件を検索できた。専用の一時ディレクトリーには検査済みの幾何レコードを置き、通常終了時と検出したエラー時に削除する。
- Rustの既定61件、全feature 62件が合格し、各構成で個別起動用のHTTP TLS試験1件を除外した。fmt、Clippy、releaseビルドと、インストール済みPython SDKの回帰19項目も合格した。

法線・UV・材質を含むOBJ、ほかの3D形式、テクスチャや自然言語からの検索は今後の対象。実データ、再三角形化、大規模データ、WindowsとLinuxでの動作は未評価。

## 再実行

[Python SDKのビルド手順](phase4-python.md#ビルドと再検証)に沿って `intelligent_archive` をインストールした環境と、ローカルのBlenderを使う。`mesh_python` はインストール先のPythonに合わせる。試作はPATH上の `blender` とmacOSの標準アプリ配置を探索し、実行ファイルを `--blender` で指定することもできる。

```sh
cargo build --release --locked --offline -p aiarc-cli
mesh_python=target/sdk-user/bin/python
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' \
  "$mesh_python" -B tests/phase5/mesh_search.py target/release/aiarc \
  --json target/phase5-mesh-results.json
```

既存のローカルアーカイブを検索する場合は `"$mesh_python" -B experiments/mesh_search.py ARCHIVE.aiarc QUERY.obj` を使う。

合成アーカイブ・クエリと原本、検索結果、実行環境、回帰結果、ソースのハッシュを保存した。証跡ZIPのSHA-256は `97175e0d74e2bef26e7fc0e1e5a2b2e3d5b650b3e7b56370c0039b9a07f6e81c`。
