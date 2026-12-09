# Phase 5　増分更新とスナップショット

2026-12-08に仕様書§12.1のローカル実装をmacOS 26.6.2（arm64、APFS）とRust 1.100.1で検証した。Snapshot 0.2は1ファイルに複数世代を保存する。新しい世代は直前のコミットを参照し、再利用できるチャンクを内容まで検証してから、変更分のDATA、メタデータ、物理マップ、Directory、Commit Footerを追記する。[ワイヤ形式](../spec/format-0.2.md)・[設計判断](adr/0016-snapshot-commits.md)

## 作成・世代の選択・復旧

```sh
aiarc pack first-directory --output first.aiarc
aiarc snapshot create first.aiarc --output history.aiarc
aiarc pack changed-directory --output changed.aiarc
aiarc snapshot update history.aiarc changed.aiarc
aiarc snapshot list history.aiarc --json
aiarc verify history.aiarc --full
aiarc snapshot export history.aiarc --generation 1 --output generation-1.aiarc
```

`snapshot update` の入力は更新後のファイル集合全体を格納したBasic 0.1。履歴へのDATA書き込みは差分で、入力の `pack` と更新前検証は入力全体に対して実行する。`inspect`・`list`・`read`・`extract` は最新世代を開く。`snapshot list` の `appended_data_bytes` は世代ごとのDATA追記量で、索引とコミットレコードの容量は `start` と `committed_end` の差に含まれる。`verify --full` は全世代を検証する。

`snapshot export` は指定世代を新しいBasic 0.1ファイルへ書き出す。世代を省略すると最新世代を選ぶ。旧版CLI、既存のGUI、Web、SDKとの受け渡しには、この0.1ファイルを使う。現在の世代から削除したファイルも履歴には残る。最新の連続した複数世代を別の履歴へ移すには `snapshot compact` を使う。[コンパクションの手順](phase5-compaction.md)

未完了の末尾を検出すると、読取時に最後の確定世代を使い、`snapshot list --json` の `recovery_bytes` に残ったバイト数を出す。新規追記には先に `aiarc snapshot recover history.aiarc` を実行する。復旧は排他ロックを取り、最新の確定世代を完全検証してから、認識済みの未完了部分だけを短縮する。完全なコミットの構造破損にはバックアップを使う。Footer書き込み後に最後の同期だけが失敗した場合は、更新を再実行する前に `snapshot list` と `verify --full` で確定状態を確認する。

## ローカル検証

| 項目 | 確認結果 |
|---|---|
| 形式互換性 | 新CLIで既存Basic・Preview・Intelligence 0.1を完全検証。旧CLIは0.2を未対応として終了。0.2の世代1を書き出した結果が既存Basic固定ベクトルにバイト一致し、旧CLIの検証・原本取得にも成功。 |
| 世代と部分読込 | 独立生成の999 B固定ベクトルで2世代を認識。構造検証と世代選択でDATAを読まず、選択した世代の原本範囲と照合。論理削除したファイルは最新世代から消え、過去世代で取得可能。 |
| 追記量 | 合成データで更新後BasicのDATAが2,097,226 B、世代2の追記DATAが74 B。同一内容と空世代の追記DATAはいずれも0 B。今回の比較は格納DATA量。 |
| 中断後の復旧 | 869,566 Bが追記された時点でプロセスを強制終了。最後の確定済み481 Bへのバイト完全一致、完全検証、再追記に成功。ファイルサイズ上限によるOSの書き込み失敗でも4,192 Bの末尾を取り除き、同じ481 Bへ復旧。 |
| 切断位置 | フレームヘッダー、DATA、メタデータ、物理マップ、Directory、Footerの6箇所で切断を再現。全箇所で確定済みの世代だけを返し、復旧後のファイルは同一。 |
| 不正入力と競合 | 破損した長さ・親参照・索引・Footer・DATAと、所定位置外のFooterを該当する検証で拒否。既存出力、シンボリックリンク、ハードリンク、Writerロック競合で元のバイトを保護。256世代と1世代当たり16 MiBの上限を検証。 |

macOSのCLI統合試験は16群合格。Rust workspaceではfmt、全featureのClippy、releaseビルドに成功し、テストは既定53件、既定featureなし53件、全feature 54件が合格した。HTTP用の個別起動TLS試験1件は各構成で除外されている。ローカルRustSec DBを使ったworkspace 287依存の監査では該当0件。cargo-denyの4分類は合格し、既存の推移依存重複警告6件を記録した。

macOSの追加スモーク試験13項目では、異なる圧縮設定でも同じチャンクを再利用し、復旧後の再追記結果が中断なしの履歴とバイト一致することを確認した。Windows x64 CLIをクロスビルドし、Wine 11.0とAPFSでの10項目も合格した。macOS CLIとの双方向の原本照合、0.1書き出し、608 Bの末尾復旧と再追記を含む。既存Web ReaderのWasmも再ビルドした。デバイスの電源断と全世代の索引合計64 MiB境界の実測は未実施。追加検証ではWindows実機のNTFSとLinuxのext4でも双方向交換と復旧を確認した。[追加検証結果](phase5-native.md)

証跡ZIPのSHA-256は `c45290d77cfa969c1136f0d0486db1ebba2cc1e747579b880396e91e643e34cc`。ZIP内の `SHA256SUMS` で各ファイルを再照合できる。

## 再検証

統合試験はPython 3.10以上と `blake3==1.0.8` を使用する。`OLD_AIARC` にはSnapshot導入前のローカルCLIを指定する。今回使用した旧版バイナリのSHA-256は `dbf5fa3dbd2a1fd3dcbf41a94fb649664f4c36957c3a01f584235c39800845f0`。強制終了とファイルサイズ制限の試験はPOSIXで実行する。

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --all-features --locked --offline -- -D warnings
cargo test --workspace --all-features --locked --offline
cargo build --workspace --release --locked --offline
python3 tests/phase5/snapshot_vector.py
python3 tests/phase5/snapshot.py target/release/aiarc --legacy-cli "$OLD_AIARC"
```

変更不能なチャンクオブジェクトと条件付きマニフェスト更新を使う差分同期をローカルで検証した。各リビジョンを単一のBasic 0.1へ復元できる。[ローカル差分同期](phase5-delta-sync.md)・[コンパクション](phase5-compaction.md)・[暗号化と署名](phase5-protection.md)
