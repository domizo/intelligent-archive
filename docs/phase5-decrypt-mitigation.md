# `protect decrypt` の一時平文対策

従来の `protect decrypt` では、出力名への公開前にプロセスが強制終了すると、名前付きの一時平文が残った。復号内容の完全検証を保ち、一時ファイルの扱いを変更した。アーカイブの形式と既存出力の上書き拒否は従来どおり。[設計](adr/0035-plaintext-staging-lifetime.md)・[変更前の実測](phase5-decrypt-interrupt.md)

## 検証方法

同じ固定シードから192 MiBの合成原本を作り、復号の一時ファイルが途中まで書かれた時点で、試験が起動したプロセスだけを強制終了する。macOSは開いたファイルのメタデータ、LinuxとWindowsはメタデータと平文の先頭を確認する。出力先のディレクトリーを調べ、最終出力名と名前付きの一時ファイルがなく、無関係な確認用ファイルが保持されていることを確認する。

同じ出力名への再実行で `verify --full` とアーカイブ全体・格納原本のSHA-256一致を確認する。最初から既存出力がある場合と、処理中に別のプロセスが先に出力名を取得した場合も、終了コード7で拒否し、既存ファイルを保持することを確認する。[共通ハーネス](../tests/phase5/decrypt_mitigation.py)

## 3環境の実測

2026-12-09（JST）。3環境とも1回目の試行で途中停止を観測した。一時ファイルのサイズは停止の時点によって変わる。

| 環境 | 停止前に観測した一時ファイル | 対策前に名前付きで残った平文 | 対策後に名前付きで残った平文 |
|---|---|---:|---:|
| macOS 26.6.2 arm64実機／APFS | 786,432 B、リンク数0、モード `0600` | 524,288 B | 0 B |
| Linux x86_64／ext4（Debian 12.15、ネットワーク無効のLinuxKitコンテナー） | 262,144 B、リンク数0、モード `0600` | 262,144 B | 0 B |
| Windows 11 x64実機／固定NTFS | 5,767,168 B、OSがクローズ時に消す一時リンク1件 | 4,980,736 B | 0 B |

3環境とも、途中停止後は最終出力名も存在しなかった。再実行では `verify --full` に合格し、復号したアーカイブ全体と格納原本がそれぞれ元のバイト列と一致した。既存出力・途中で取得された同名ファイルはいずれも終了コード7で保持された。Windowsは02:39 JSTにネイティブAMD64の固定NTFSで確認し、再実行の出力が実行ユーザーのACLを継承した。試験領域の削除とRDPの一時共有解除も確認した。

macOSでは `cargo fmt`、Clippy、releaseビルド、既定機能なしのコンパイルが成功した。既定構成のテスト63件と全機能の64件が合格し、各構成の独立起動用HTTP TLS試験1件は除外。暗号化・署名の回帰16項目と保護検索の原本照合3件・認証拒否4件も合格した。Linuxは対象のRustテスト2件と旧0.3固定ベクトルの復号が合格した。

検証範囲は `protect decrypt` のプロセス終了後に出力先から参照できるファイル。物理電源断や、ストレージ・キャッシュ・バックアップにコピーが残る条件は対象外。必要なOSとファイルシステムの操作が使えない復号先ではエラーになる。[利用上の扱い](phase5-protection.md)

## 証跡と再実行

3環境のCLI、元の合成原本、再実行の出力、Windows返却ZIPをそれぞれSHA-256で照合した。証跡ZIPのSHA-256は `57956890ef4f9ef11974f5e5993a1b1343fc36b3dc24d99197cb088daaca5e31`。[実測JSON](../benchmarks/results/phase5-decrypt-mitigation.json)

macOS・Linuxでは、対応する出力先のファイルシステム上で次を実行する。Windowsでは固定NTFSを確認するオフラインのキットを使用し、Macで返却結果を照合した。[Windowsキット生成](../tests/phase5/windows_decrypt_mitigation_package.py)・[返却結果の照合](../tests/phase5/windows_decrypt_mitigation_return.py)

```sh
cargo build --release --locked -p aiarc-cli --all-features
python3 -B tests/phase5/decrypt_mitigation.py target/release/aiarc \
  --json target/decrypt-mitigation.json --work-parent target
```
