# Phase 5　Snapshot 0.2の履歴コンパクション

`snapshot compact` は最新の指定世代を保持する新しいSnapshot 0.2を作る。新しい履歴は1から始まり、コマンドは元の番号と新しい番号、それぞれのアーカイブ容量を返す。保持世代のパス、属性、更新時刻と原本バイトを引き継ぐ。[設計判断](adr/0028-snapshot-history-compaction.md)

```sh
aiarc snapshot compact history.aiarc --keep-last 3 --output compacted.aiarc --json
aiarc verify compacted.aiarc --full
```

`--keep-last` は1から元の世代数までを明示する。コンパクション後も元ファイルには過去世代が残る。新しい履歴は通常のSnapshotと同じように追記でき、指定世代を旧版CLI用のBasic 0.1へ書き出せる。

## 容量と互換性

2026-12-08、macOS 26.6.2 arm64／APFSとDocker Desktop内のDebian 12.15 x86_64ユーザー空間／LinuxKit 7.0.14で実行した。Rustは1.100.1。Linuxはネットワーク無効・非root・capabilityなしでビルド、統合試験と相互交換を実施した。[統合試験](../tests/phase5/compaction.py)・[実測JSON](../benchmarks/results/phase5-compaction.json)

| 合成試料 | コンパクション前 | コンパクション後 | 照合結果 |
|---|---:|---:|---|
| macOS・Linuxの共通試料、5世代→3世代 | 2,037,716 B | 462,337 B | 77.31%減。3→1、4→2、5→3。保持世代3件のBasic書き出しが元世代と全バイト一致 |
| macOS製をLinuxで実行、4世代→2世代 | 702,164 B | 22,964 B | 2世代のBasic書き出しが全バイト一致 |
| Linux製をmacOSで実行、4世代→2世代 | 702,050 B | 22,964 B | 2世代のBasic書き出しが全バイト一致。同じ入力をLinuxで処理した出力とも一致 |
| 上限の合成履歴、256世代→16世代 | 105,286 B | 6,646 B | 最新のBasic書き出しが原本と全バイト一致 |

共通試料では前世代からの再利用、削除後に同じ原本が戻る場合、空ファイルと空ディレクトリーを照合した。コンパクション導入前の0.2 CLIで履歴を完全検証し、そのCLIが書き出した各Basicを旧0.1 CLIで完全検証・取得できた。全部保持した場合は履歴自体が全バイト一致し、最新1世代だけの保持と、コンパクション後の再追記にも合格した。

共通試料の所要時間はmacOSの単発測定で47.3 ms、Linuxの試験環境で49.7 ms。プロセス起動、元履歴と出力の完全検証、一時ファイルの同期・公開を含む。256世代の合成試料はmacOSで160 msだった。

## 安全性と回帰

- 読み取り専用の元ファイルから作成できた。別プロセスのWriterロック、未完了の末尾、指定世代数の範囲外、シンボリックリンク・ハードリンク入力を拒否した。
- 保持対象から外れる世代のDATA破損、保持世代が参照する過去のDATA破損、最新DATA破損をそれぞれ拒否した。元の履歴と出力の全確定世代で原本digestを検証する。
- 既存出力、元ファイルと同じ出力名、ダングリングシンボリックリンクの出力を拒否した。並行作成では片方だけが確定した。書き込み容量制限による失敗では、不完全な出力が公開されなかった。元履歴のSHA-256は前後で一致した。
- 独立固定ベクトルの2世代→1世代と、空履歴の3世代→2世代、既存のSnapshot統合16群も合格した。macOSのfmt、Clippy、releaseビルドとRustの既定61件・全機能62件が合格した。個別起動用のHTTP TLS試験1件は各構成で除外した。Rust依存312件のローカル監査で該当は0件。Windows x64用CLIはクロスビルドを確認した。

この操作の対象はローカルのSnapshot 0.2。暗号化エンベロープで保護された履歴、Windows実機での実行、大規模実データの所要時間と電源断時の動作は未検証。

## 再検証

現行CLIに加え、コンパクション導入前の0.2 CLIとBasic 0.1の旧版CLIを用意する。既存の独立固定ベクトルの確認手順は、[増分更新の検証記録](phase5-snapshots.md#再検証)にある。

```sh
cargo build --workspace --release --locked --offline
python3 -B tests/phase5/compaction.py target/release/aiarc \
  --previous-cli "$PREVIOUS_AIARC" --legacy-cli "$LEGACY_AIARC" \
  --json target/phase5-compaction-results.json
```

共通試料と双方向交換の履歴、検証結果、監査、環境とソースのハッシュを保存した。証跡ZIPのSHA-256は `f139fff8899ec2e6aee2f4fc3947720243efbd3a72d77d5322812e589725c1bb`。
