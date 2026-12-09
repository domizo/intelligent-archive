# Linux x86_64とmacOS arm64の相互運用試験

2026-12-08 JST、macOS arm64上のDocker DesktopでLinux用のx86_64コンテナを実行した。Linux側はDebian Bookworm、LinuxKit 7.0.14、Rust 1.100.1の `x86_64-unknown-linux-gnu`。amd64ユーザー空間の実行であり、CPU性能の測定にはこの環境を使っていない。

## 実行方法

Linux側のコンテナにはプロジェクトのソースコピーと `cargo vendor --locked` の依存ソースを読み取り専用でマウントした。ビルド先と交換ファイルのみを書き込み可能とした。ネットワークは無効、Linux capabilityはすべて除去、実行ユーザーは非root。使用イメージは `rust:1.100.1-bookworm` のlinux/amd64。Linux用のClippyとrustfmtはRust 1.100.1のリリースmanifestのSHA-256を照合した上で追加した。

両OSのRust 1.100.1環境でも以下で再現できる。オフラインの場合はあらかじめ依存を取得するか、vendorディレクトリをCargoのsource replacementに指定する。

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline
cargo build --workspace --release --locked --offline
```

交換用に空のディレクトリを用意する。macOSとLinuxで同じ成果物を読み書きできる場合の例。

```sh
# macOS
python3 tests/exchange.py create target/release/aiarc exchange/macos.aiarc
# Linux
python3 tests/exchange.py verify target/release/aiarc exchange/macos.aiarc
python3 tests/exchange.py create target/release/aiarc exchange/linux.aiarc
# macOS
python3 tests/exchange.py verify target/release/aiarc exchange/linux.aiarc
```

作成元・受取側ともfull検証と新規ディレクトリへの展開を行い、原本を独立生成して照合する。比較対象には重複ファイル、空ファイル、日本語名の空ディレクトリが含まれる。OS固有のmodeやmtimeを格納するため、両OSのアーカイブ自体のバイト一致は合格条件に含めていない。

## 結果

Linux側はfmt、Clippy、全テスト24件、releaseビルドを終了コード0で通過した。24件の内訳はCLI契約2、Writer単体2、ファイルシステム5、Reader 7、形式8。Linux実行でcap-stdのO_PATHディレクトリハンドルに対する属性復元とfsyncの失敗を検出した。既存のディレクトリハンドルを起点に `.` を読み取り可能なハンドルとして再オープンし、全ゲートを再実行した。

| 作成OS | サイズ | アーカイブSHA-256 | 検証・展開・全パス/バイト照合 |
|---|---:|---|---|
| macOS 26.6.2 arm64 | 1,081 B | `f8ff9cda7d722ed7a02907d0295f042ecd85179d2cc9e4fcb16d21ea7ea4d3be` | macOS、Linuxとも成功 |
| Debian Bookworm x86_64 | 1,081 B | `0e543cafb1b21706ddedcbac54f2b1f780df769949a7f58ed1ee750806610053` | Linux、macOSとも成功 |

全6エントリのうち通常ファイル4件、ディレクトリ2件。論理サイズ2,097,196 B、ユニークチャンク3件。Linux側の実行ログはローカルの `.local-ia/linux/quality.log`、当回の受け渡しファイルは `.local-ia/linux/exchange/final/` にある。Windows 11 Proとの追加試験でも、Linux作成物のWindowsでの復元とWindows作成物のLinuxでの復元がともに一致した。 [検証コード](../tests/exchange.py)・[Windowsとの交換記録](windows.md)
