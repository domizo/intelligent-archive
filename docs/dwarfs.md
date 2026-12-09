# DwarFSとの比較

Phase 5のDwarFSアーカイブの一覧・部分読み取り・完全検証は、別の互換試験にまとめた。[DwarFS Readerの読み取り互換](phase5-dwarfs-reader.md)

2026-12-08 JST、macOS 26.6.2 arm64の同じApple M3 Max・APFS上で実行した。DwarFS 0.15.10の独立CLIを使い、生成・展開・一覧・ブロック整合性検査をそれぞれ5回測定した。B01〜B06と全体の入力manifestはBasicの測定記録と一致した。35回の展開すべてで通常ファイルのBLAKE3、空ファイル、ディレクトリ、パスが一致した。B07の完了後、他方式の最終測定と時間帯を分けて実施した。OSキャッシュは消去せず、他のデスクトッププロセスは通常どおり動作していた。

| データ | DwarFS (B) | Basic (B) | DwarFS 作成 (ms) | DwarFS 展開 (ms) |
|---|---:|---:|---:|---:|
| combined | 3,859,035 | 4,171,600 | 2,011.0 | 108.9 |
| B01 | 4,500 | 46,121 | 87.5 | 89.2 |
| B02 | 318,594 | 453,388 | 412.7 | 78.4 |
| B03 | 33,437 | 63,407 | 763.3 | 72.3 |
| B04 | 886,691 | 886,952 | 138.9 | 65.1 |
| B05 | 584,836 | 601,995 | 696.8 | 79.0 |
| B06 | 2,098,169 | 2,119,484 | 278.8 | 78.4 |

DwarFSは全体でBasicより312,565 B（7.49%）小さかった。B01の多数の小ファイルで差が大きく、B04のPNGでは差は261 Bだった。時間はCLIの起動と共有ライブラリの解決を含むwall timeの中央値。今回のDwarFSは独立領域をDYLD_LIBRARY_PATHで指定したため、標準インストールとはライブラリ探索経路が異なる。全体の5回の範囲は作成1.696〜2.836秒、展開0.083〜0.176秒。各試行のCPU時間・peak RSS・一覧と検証の時間は [生データ](../benchmarks/results/dwarfs.json) に記録した。

## 再現方法

Phase 0の実験用Python環境を用意し、DwarFSの3つの実行ファイルをPATHに置いて、プロジェクトのルートで実行する。実行場所を明示する場合は `--bin-dir` を使える。

```sh
python -m benchmarks.dwarfs --output benchmarks/results/dwarfs.json
```

作成は既定の圧縮レベル7、圧縮ワーカー1（scanner/segmenter各1）、履歴記録なし。受取側のワーカーは1。各方式のCLIの並列モデル、整合性処理、同期書き込みの保証には違いがある。DwarFSのverifyでは格納ブロックの整合性を調べ、展開したファイルのBLAKE3は別途Pythonで全件検査した。

```sh
mkdwarfs -i INPUT -o SAMPLE -l 7 -N 1 --no-history --log-level error
dwarfsck -i SAMPLE -l -n 1
dwarfsck -i SAMPLE --check-integrity -q -n 1
dwarfsextract -i SAMPLE -o NEW_EMPTY_DIRECTORY -n 1 --log-level error
```

使用したarm64 TahoeのHomebrew bottleのSHA-256は `c6144bd876c57ab6f34ed5624ac9a5f7f05d49d672d5d7d1f905901c5bc97923`。不足していた共有ライブラリも公式bottleのSHA-256を照合し、無視対象の作業領域内に置いた。既設のHomebrewライブラリは読み取り専用で使用した。比較ツールのコードやライブラリはBasicにリンク・同梱していない。 [HomebrewのDwarFS情報](https://formulae.brew.sh/formula/dwarfs)・[上流リリース](https://github.com/mhx/dwarfs/releases/tag/v0.15.10)
