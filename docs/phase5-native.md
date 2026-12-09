# Phase 5　Windows・Linuxのスナップショット検証

2026-12-08。Snapshot 0.2で作成した2世代の履歴をmacOSとWindows実機、macOSとLinuxの間で交換する。旧版CLIには各世代をBasic 0.1として書き出し、完全検証、原本の取り出し、パス・サイズ・SHA-256を照合する。中断試験では実際の更新プロセスをDATA追記中に停止し、最後の確定世代まで復旧してから更新を再試行する。[Snapshot 0.2形式](../spec/format-0.2.md)・[macOSでの先行検証](phase5-snapshots.md)

## 試料と合格条件

各OSで別々に合成原本を `pack` し、`snapshot create` と `snapshot update` で履歴を作成する。世代間で維持する日本語パスとバイナリ、変更するテキスト、追加と論理削除、空ファイル・空ディレクトリー、作成OSの識別子を含む。受け手は `verify --full`、最新世代の展開と範囲読み取り、世代1と最新世代の0.1書き出しを行う。旧版では書き出し2点を検証・展開し、独立して生成した原本一覧と照合する。[交換試験と原本生成器](../tests/phase5/exchange.py)

中断前の確定部分、検出した未確定バイト数、`recover` の削除量、復旧後のバイト一致、再追記後の完全検証を記録する。中断させるのは試験が起動した子プロセスに限る。Windowsでは固定NTFSであることをWin32 APIで確認し、LinuxではローカルDocker Desktop内のLinuxカーネルとext4を使用する。[Windows検証スクリプト](../tests/phase5/windows_snapshot_probe.py)・[Linux中断試験](../tests/phase5/snapshot.py)

## Windows実機の結果

前回と同じWindows 11 x64（ビルド22631、CPython 3.13.17）で実行した。Win32 APIでx64のネイティブプロセスと固定ディスク上のNTFSを確認した。Mac製の履歴を開き、Windowsでも別の2世代の履歴を生成した。返却されたWindows製の履歴をMacで完全検証し、両世代の0.1書き出しを旧Mac CLIで展開・読み取りした。

Windowsでは、Mac製・Windows製の各2世代を0.1として書き出し、Phase 1の旧Windows CLIで完全検証・展開した。各世代の6ファイルと2ディレクトリーは原本一覧に一致した。独立した0.2固定ベクトルから書き出した世代1も、既存の0.1固定ベクトルに全バイト一致した。

強制終了試験では、次世代のDATAを確認したファイル長は71,868 B、終了後の長さは170,693 Bだった。`recover` は未確定部分170,212 Bを取り除き、確定済みの481 Bを完全一致で復元した。再追記した履歴は中断なしの履歴とSHA-256が一致し、96 MiBの合成原本を取り出して照合できた。

## Linuxの結果

Apple Silicon上のローカルDocker Desktopで、Debian 12のLinux x86_64環境（カーネル7.0.14-linuxkit、ext4、Rust 1.100.1）を使用した。試験データはLinux側のext4ボリュームに置き、ネットワークを無効にして実行した。Rust workspaceのfmt、全featureのClippy、releaseビルドが成功し、テストは既定51件、全feature 52件が合格した。個別起動のTLS試験1件は各構成で除外されている。

CLI統合試験は16群すべて合格した。Writerを一時停止し、追記したDATAの先頭4,096 Bを更新元と照合してから `SIGKILL` で終了した。`recover` は416,990 Bを取り除き、確定済みの481 Bへバイト完全一致で復旧した。完全検証と再追記も合格した。OSのファイルサイズ制限で実際に書き込みが失敗したケースでも4,192 Bの末尾を除いて同じ確定状態に戻った。フレームの6箇所の切断、既存出力・Writerロックの競合、完全なフレームの破損拒否も確認した。

## 双方向交換と旧版CLI

| 交換方向 | Snapshot 0.2 | 旧版CLIで読み取れたBasic 0.1 |
|---|---:|---:|
| macOS → Windows | 2,284 B・2世代を完全検証 | 2/2世代 |
| Windows → macOS | 2,262 B・2世代を完全検証 | 2/2世代 |
| macOS → Linux | 2,284 B・2世代を完全検証 | 2/2世代 |
| Linux → macOS | 2,284 B・2世代を完全検証 | 2/2世代 |

4方向の受け手で計8件の0.1書き出しを旧版CLIから検証・展開した。世代ごとの6ファイルのパス・サイズ・原本と2ディレクトリーが照合に合格した。同じ履歴を各OSで書き出した0.1ファイルのSHA-256も一致した。

## 証跡

3 OSが作成した合成履歴、交換結果、Windows実機の返却ZIPと来歴、Linuxの実行環境とテストログ、照合用の `SHA256SUMS` を保存した。ZIPのSHA-256は `e0dc7129f8f1351168ddbb826475813e0b9babcd3beb86037cab93a64ed6c4fb`。今回の耐障害試験はプロセス強制終了とOS書き込みエラーまでを対象とした。

## 再検証

作成元に対応するOSで `create` を実行し、別のOSで `verify` を実行する。`NEW_AIARC` には現行CLI、`OLD_AIARC` には受け手のOSで動くSnapshot導入前のCLIを指定する。Windows用キットは `tests/phase5/windows_snapshot_package.py` で作成できる。

```sh
python3 -B tests/phase5/exchange.py create "$NEW_AIARC" "$OLD_AIARC" macos macos.aiarc \
  --receipt macos-self.json
python3 -B tests/phase5/exchange.py verify "$NEW_AIARC" "$OLD_AIARC" macos macos.aiarc \
  --receipt receiver-from-macos.json
python3 -B tests/phase5/snapshot.py "$NEW_AIARC" --legacy-cli "$OLD_AIARC" \
  --work-parent /tmp --output snapshot-linux.json
```
