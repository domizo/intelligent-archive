# 復号処理の強制終了と後片付け

この記録は対策前のCLIによる検証。現行実装と対策後の結果は[一時平文対策](phase5-decrypt-mitigation.md)を参照。

2026-12-09（JST）。0.3の `protect decrypt` で、アーカイブの公開前に復号プロセスが強制終了した場合を検証した。試料は各環境で同じ固定シードから生成した192 MiBの合成データ。専用ディレクトリーを使用し、試験が起動した復号プロセスだけを停止する。[共通の検証手順](../tests/phase5/decrypt_interrupt.py)・[セキュリティレビュー](release-security-review.md)

復号中に `.aiarc-protection-*` の実データを読み、元のBasicの平文先頭と一致し、完全なアーカイブ長に達していないことを確認する。macOSとLinuxでは `SIGSTOP` を確認してから `SIGKILL`、Windowsでは `TerminateProcess` を使う。停止後に、観測したものと同じ通常ファイルか、残留した全バイトが元の平文の先頭部分に一致するか、最終出力名が存在しないかを確認する。OSが稼働した状態で試験した。物理電源断後の耐久性は未検証。

## 3環境の結果

すべての環境で、公開前の強制終了後に、一時ファイルに不完全な平文が残った。残留した全バイトが元のBasicの先頭と一致し、指定した最終出力名は存在しなかった。表のバイト数は今回停止した時点の測定値。

| 環境 | 停止後に残った一時平文 | 残留ファイルのアクセス権 | 最終出力名 |
|---|---:|---|---|
| macOS 26.6.2 arm64実機／APFS | 524,288 B（512 KiB） | モード `0600` | 存在せず |
| Linux x86_64／ext4、Debian 12.15・Docker DesktopのLinuxKit | 262,144 B（256 KiB） | モード `0600` | 存在せず |
| Windows 11 x64実機（ビルド22631）／固定ローカルNTFS | 4,980,736 B（4.75 MiB） | 保護した作業先から実行ユーザーの許可ACEを1件継承 | 存在せず |

3環境とも、特定した一時ファイルだけを除去し、同じ出力名への再実行で `verify --full` とBasic全体・格納した原本のSHA-256照合に合格した。既存の最終出力に対する再実行は終了コード7で拒否され、出力・入力・別に置いた確認用ファイルは保持された。macOSでは別途、識別情報が異なるファイル、シンボリックリンク、複数のハードリンクを持つファイルを削除対象から外すことも確認した。

Windowsの初回試験は、同梱Pythonの `mkdir(mode=0o700)` が作業ディレクトリーに独自のDACLを設定したため、検証用のACL照合で停止した。作成方法を修正し、保護した親のDACLを子に継承させ、同じCLIで再試験した。2026-12-09 01:32 JSTの試験で、残留ファイルのDACLと試験領域の後片付けを確認した。RDP共有の使用はキットと結果ZIPの受け渡しに限り、受領後に設定を元に戻して切断した。

## 安全な後片付けと再実行

1. 復号を実行したプロセスが終了したことを確認する。同じ作業先で動いている別の処理がある間は、その処理の一時ファイルに触れない。
2. 最終出力名を確認する。すでにファイルがある場合は、上書きや削除をせず、`aiarc verify OUTPUT --full` と、入手できる場合は期待するハッシュで完全性を確認する。上書きが不要な別名で再実行できる。
3. 最終出力がなく残留平文がある場合、今回の実行が作ったと特定できた通常ファイルだけを取り除く。試験では物理ファイルの識別情報を照合し、リンクやWindowsの再解析ポイントを拒否し、対象と同じ場所に置いた別のファイルを保持した。対象が分からない場合は、共有先や複数の実行の一時ファイルをパターン指定で一括削除しない。
4. 管理したディレクトリーで `aiarc protect decrypt SEALED --output OUTPUT` を先頭から実行し、終了状態と `aiarc verify OUTPUT --full` を確認する。試験では、同じ出力名への再実行後に、アーカイブ全体と中の原本のSHA-256を照合した。既存出力を指定した再実行は拒否され、元のファイルが保持されることも確認する。

残留ファイルの除去は、スナップショット、バックアップ、ストレージ上の全コピーの消去を保証しない。機密データの作業先は、共有や同期から外し、他の一般利用者がアクセスできないディレクトリーを選ぶ。[出力と鍵を扱う手順](phase5-protection.md#鍵と公開範囲)

## 検証の再現

macOS・Linuxでは、保護機能を含むリリースビルドと、新しいJSONの保存先を指定する。試験用ディレクトリーは実行後に後片付けされる。LinuxではCLIと合成データの作業領域をローカルext4に置いた。

```sh
cargo build -p aiarc-cli --release --all-features --locked
python3 -B tests/phase5/decrypt_interrupt.py target/release/aiarc --json target/decrypt-interrupt.json
```

Windowsでは、レビュー済みCLIと組み込みPythonを同梱したオフラインのキットを使用した。プローブが、ネイティブAMD64・固定NTFS・対象機のIPと、作業先のDACLを確かめてから試験を始める。返却ZIPには結果JSONと短い実行ログだけを含め、Macでキットと受領書のSHA-256およびCLIの由来を照合する。[キット生成](../tests/phase5/windows_decrypt_interrupt_package.py)・[実機プローブ](../tests/phase5/windows_decrypt_interrupt_probe.py)・[返却ZIPの照合](../tests/phase5/windows_decrypt_interrupt_return.py)

macOSの既定構成で `cargo fmt`、Clippy（警告をエラー扱い）、releaseビルドが成功した。`cargo test` は61件合格・失敗0件で、別起動用のHTTP TLS試験1件が実行対象外。証跡ZIPのSHA-256は `2e42d54c68b6fcbe62d5f6e7947e7aa62012673e37ee897be6528c939082e84b`。[実測JSON](../benchmarks/results/phase5-decrypt-interrupt.json)
