# Phase 5　差分同期ストアのコンパクション

`aiarc sync compact` は、開始時の `HEAD` からたどれる全リビジョンを、別のパスに作る新しいストアへコピーする。確定したマニフェストとオブジェクトのハッシュを維持する。同じIDで旧版を取得できるため、過去のリビジョンから参照されるオブジェクトも保持する。中断や競合で確定履歴から参照されないオブジェクトを新しいストアから除外する。[設計判断](adr/0030-sync-store-compaction.md)・[ストア形式と上限](../spec/delta-sync-local.md#ストアのコンパクション)

```sh
aiarc sync compact local-store --output compacted-store --json
aiarc sync pull compacted-store --output restored.aiarc
aiarc verify restored.aiarc --full
```

出力先には入力ストアの外にある未使用のパスを指定する。`omitted_objects` と `omitted_bytes` は、開始時の履歴で参照されず、元ストアを走査した時点に存在した正規名の通常ファイルを数える。非正規名やリンクなどは `ignored_entries` に含める。元ストアの空き容量は新しいストアを作っただけでは増えない。同じ原本は過去のリビジョンやバックアップに残る場合がある。

## 容量と互換性

2026-12-08にmacOS 26.6.2 arm64／APFSと、Docker Desktop内のDebian 12.15 x86_64／LinuxKit 7.0.14で検証した。Rust 1.100.1を使用し、Linuxはネットワーク無効かつ非rootで実行した。[実測JSON](../benchmarks/results/phase5-sync-compaction.json)

| 合成試料 | 元ストアのオブジェクト | 新しいストアのオブジェクト | 除外したオブジェクト |
|---|---:|---:|---:|
| 共通試料、確定済み3版 | 31個、1,581,227 B | 24個、1,185,685 B | 7個、395,542 B（25.01%） |
| macOS→Linux→macOSの交換試料、確定済み3版 | 42個、2,351,383 B | 24個、1,037,638 B | 18個、1,313,745 B（55.87%） |

容量は `objects/` にある正規名の通常ファイルの格納長。マニフェストを含み、ファイルシステムの管理領域や一時ファイルを除く。共通試料の単発実行はmacOSで170.6 ms、Linuxで90.7 ms。CLI起動、全履歴の検証、同期、公開まで含む。

共通試料のすべてのリビジョンを、両OSで導入前の同期CLIから復元し、元のBasicと全バイト照合した。そのCLIで整理後のストアへ第4版を追記し、現行CLIから復元できた。交換試料ではMac製ストアをLinuxで整理してMacへ戻した。両OSが同じ入力を整理した結果は、マニフェストを含む全オブジェクトと新旧すべてのBasicが一致した。辞書付きBasicの別試料もMacで全バイト一致した。

## 競合・中断・異常系

- 書き手がHEADの確定ロックを待つ間にコンパクションを実行し、その書き手が用意した未確定オブジェクトを除外した。両OSで、HEADを固定した直後のコンパクションを一時停止し、元ストアで次の更新を確定する試験も行った。公開されたストアから開始時の最新版を全バイト復元し、元ストアからは更新版を取得できた。走査で観測した更新版のオブジェクトは、開始時の履歴に対する除外数に含まれた。
- 過去のマニフェスト・データの欠落と破損、既存の出力、元ストア配下への出力、シンボリックリンク、書き込み容量制限などを拒否した。異常系はmacOSで12件、Linuxで11件。macOSの1件は大小文字が異なる入力パスの別名を使った。通常の書き込み失敗では出力と一時ディレクトリは残らず、入力のファイル内容も一致した。
- 両OSで同じ出力先への並行処理は片方だけが成功した。未確定オブジェクトだけが残った空ストアから空の新ストアを作れた。正規名のシンボリックリンクとFIFOは内容を読み込まずに除外した。
- macOSでfmt、Clippy、リリースビルドが合格した。ワークスペースのRustテストは既定61件、全機能62件が合格した。独立起動用のHTTP TLS試験は各構成で1件除外した。差分同期の既存統合試験も合格し、ローカルRustSecデータベースでRust依存312件に該当はなかった。Windows x64はクロスビルドと実機での追加検証に合格した。電源断は未検証。[Windows実機の結果](#windows実機での追加検証)

## 再検証

コンパクション導入前の各OS用の同期CLIを `PREVIOUS_AIARC` に指定する。

```sh
cargo build --workspace --release --locked --offline
python3 -B tests/phase5/sync_compaction.py target/release/aiarc \
  --previous-cli "$PREVIOUS_AIARC" --json target/sync-compaction-results.json
```

交換用の合成ストア、各リビジョンのBasic、実測値とハッシュを保存した。ZIPのSHA-256は `ced2766175e9643345eceb4a63df12554bb2d2c11e2e902d772a1df926cbadc0`。

## Windows実機での追加検証

2026-12-08にWindows x64実機（OSビルド `10.0.22631`）の固定NTFSで6群すべてに合格した。Mac製ストアの確定済み3版を現行・旧版Windows CLIで復元し、元のBasicに全バイト一致した。Windowsから戻したストアの全24オブジェクトは同じ試料をmacOSとLinuxで整理した結果と一致し、Macでも新旧全3版を元のBasicと照合した。[実測JSON](../benchmarks/results/phase5-sync-compaction-native.json)

| 項目 | Windows／NTFSの結果 |
|---|---:|
| 整理前の正規オブジェクト | 42個、2,351,383 B |
| 整理後の正規オブジェクト | 24個、1,037,638 B |
| 除外した未参照オブジェクト | 18個、1,313,745 B（55.87%減） |
| 整理の単発実行時間 | 42.0 ms |

整理後のストアのコピーに旧版CLIで第4版を追記し、現行CLIで復元できた。書き手が確定ロックを待っている間の別試験では、未確定マニフェストを除外した3版のストアが公開され、その後に書き手の更新も確定した。2件が同じ出力先を使った場合は片方だけが成功した。NTFSジャンクション3箇所と過去版の欠落・破損など、異常系11件を拒否した。

証跡ZIPはWindowsからの返却ZIP、配布キットのマニフェスト、Macによる照合結果を収録した。SHA-256は `69736d1f42ab9dc59d0d20338d3a7bf975a240a2be3e8fa7dbbdb1b9875d634f`。

### 実機検証の再実行

今回のキットは19,074,335 B、SHA-256は `839128b15ac6e8f9c42695b86101cdd1c4c004429429d389ec3707b33a04b888`。キットの全92ファイルのハッシュを確認した。再作成時には証跡の `SOURCE_SHA256SUMS` に対応するソースと、前回の差分同期実機検証キットを使う。

```sh
python3 -B tests/phase5/windows_sync_compaction_package.py
```

生成した `target/phase5-sync-compaction-native/windows-kit` 内の2ファイルを同じWindowsフォルダーへコピーし、`START-SYNC-COMPACT.cmd` を起動する。実行ファイルとPythonは同梱されており、一般ユーザー権限で `%LOCALAPPDATA%` の新しい検証用ディレクトリを使用する。終了時に選択される `sync-compact-…-results.zip` をMacへ戻し、そのパスを `RETURNED_ZIP` に設定する。

```sh
python3 -B tests/phase5/windows_sync_compaction_return.py "$RETURNED_ZIP" \
  --kit target/phase5-sync-compaction-native/windows-kit/sync-compact-kit.zip \
  --json target/phase5-sync-compaction-native/verified.json
```
