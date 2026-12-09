# Phase 5　Linuxの読み取り専用マウント検証

`aiarc-mount` を追加した。LinuxのFUSEにBasic 0.1アーカイブを読み取り専用で公開し、通常のファイル操作で一覧や原本を取得できる。Zstandard辞書もCore経由で読み取る。データを読むときは要求範囲に重なるチャンクをCoreが検証する。[実装](../experiments/fuse-mount/src/linux.rs)・[設計判断](adr/0025-linux-read-only-mount.md)

## 実マウントと安全性

2026-12-08、Apple M3 MaxのDocker Desktop内で、LinuxKit 7.0.14のarm64カーネルとDebian 12 x86_64ユーザー空間を使った。Rustは1.100.1。マウント試験のコンテナは外部通信を無効にし、ルートと合成試料の実行キットを読み取り専用にした。FUSE用の `/dev/fuse` と `CAP_SYS_ADMIN` を渡し、一時データとマウント先にはコンテナ内のtmpfsを使った。カーネルのマウント情報で `ro,nosuid,nodev,noexec,default_permissions` を確認した。[DockerのFUSE例](https://docs.docker.com/engine/containers/run/#runtime-privilege-and-linux-capabilities)

| 確認項目 | 結果 |
|---|---|
| Basicの一覧と原本照合 | 日本語・入れ子・空ディレクトリーを含む392項目。うち384項目のディレクトリーを複数の応答にまたがって列挙し、原本試料4件を全バイト照合 |
| 範囲読み込み | チャンクをまたぐ位置、EOFの直前・一致・超過を含む6条件で原本と一致 |
| 辞書付きBasic | 辞書付きチャンク2個を含む固定ベクトルをマウントし、原本4件を照合 |
| 変更操作と出力保護 | 書き込み、作成、改名、削除、mkdir、chmodが拒否。非空、シンボリックリンク、他ユーザーが書き換えられる親、空の既存マウントへの起動を拒否 |
| 破損とマウント後の変更 | 破損と重なる読み込み、読み込み済み原本を背後で変更した後の読み込みが `EIO`。破損範囲から離れた箇所は原本と一致 |
| アンマウント | 各試験でカーネルのマウントが消え、プロセスが正常終了。正常試料のアーカイブは前後のSHA-256が一致 |

最終試験の1回では、基本試料のマウントを約26 msで検出し、チャンクをまたぐ300 KiBの `pread` は約1.04 msだった。マウントの検出は25 ms間隔のポーリングで計測した。[実測JSON](../benchmarks/results/phase5-mount.json)

マウント版ではアーカイブ64 GiB、メタデータ32 MiB、解析時のCore予算128 MiB、登録10万項目、1回の範囲読込16 MiB、チャンクキャッシュ32 MiBを上限とした。対象はローカルのBasic 0.1。スナップショット0.2、暗号化0.3、非rootのデスクトップLinux、macOSとWindowsの実マウント、大規模アーカイブの性能は未検証。

独立した試作のLinuxリリースビルドとClippyが合格した。macOSの既存workspaceはfmt、Clippy、releaseビルドと、既定61件・全機能62件の試験が合格。各構成で個別起動用のHTTP TLS試験1件を除外した。ローカルRustSec DBの1,627件と試作用lockfileの103依存を照合し、既知脆弱性の該当は0件。cargo-denyのadvisories・bans・licenses・sourcesも合格し、推移依存の複数版などの警告を記録した。

## 再実行

Linux 5.8以降で `/dev/fuse` を使える環境を用意する。一般ユーザーでの起動にはディストリビューションのFUSEマウント用ヘルパーが必要な場合がある。依存を取得済みの環境では以下でビルドする。

```sh
cargo build --release --locked --offline -p aiarc-cli
cargo build --release --locked --offline --manifest-path experiments/fuse-mount/Cargo.toml
python3 -B tests/phase5/mount.py target/release/aiarc \
  experiments/fuse-mount/target/release/aiarc-mount --json target/phase5-mount-results.json
```

普段の利用では、自分が所有する空ディレクトリーを作り、端末で `aiarc-mount sample.aiarc view` を起動する。利用後は別端末から `fusermount3 -u view` を実行する。今回の隔離コンテナでは `umount` を使った。

macOSではmacFUSEにmacOS 15.4以降のFSKitバックエンドがあり、提供されるマウントオプションと権限制御の確認が必要。WindowsではWinFspにFUSE互換APIがあり、Windows側のファイル名・ACL、インストール条件、各実行環境での挙動が確認項目となる。[macFUSEのバックエンド](https://github.com/macfuse/macfuse/wiki/FUSE-Backends)・[WinFspのFUSE API](https://winfsp.dev/doc/WinFsp-FUSE-Tutorial/)

2種類の合成アーカイブ、実行方法、実測、依存監査、回帰試験とソースのハッシュを保存した。Basic試料は同じ条件でmacOSのCLIから再生成しても、Linuxで実マウントしたアーカイブのSHA-256と一致した。証跡ZIPのSHA-256は `0d41c2be52bb926cb130d3af11562fbc8f43b08574eef8ac842d46c754dc00b5`。
