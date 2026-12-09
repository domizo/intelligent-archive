# Phase 5　Basicアーカイブのローカル差分同期

`aiarc sync` は、格納済みチャンクから不変オブジェクトを作って再利用する。マニフェストで順序と全体のハッシュを持ち、書き手が明示したHEADと現在のHEADが一致した更新だけを確定する。取得時には1ファイルのBasic 0.1に戻し、すべての原本を検証してから新しいパスに公開する。[ストア形式](../spec/delta-sync-local.md)・[設計判断](adr/0029-local-delta-sync.md)

```sh
aiarc sync init local-store
aiarc sync push local-store initial.aiarc --expect none --json
head=$(aiarc sync head local-store --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["manifest"])')
aiarc sync push local-store updated.aiarc --expect "$head" --json
aiarc sync pull local-store --output current.aiarc
aiarc sync pull local-store --manifest "$head" --output previous.aiarc
aiarc verify current.aiarc --full
```

Snapshot 0.2を渡すと最新世代をBasicへ投影する。`push --generation N` で別の確定世代を選べる。同期ストア側のリビジョンは1から始まり、1回の `push` で1版進む。出力とストア初期化には、新しい名前と管理下にある既存の親ディレクトリを使う。

## 書き込み量と互換性

2026-12-08にmacOS 26.6.2 arm64／APFSと、Docker Desktop内のDebian 12.15 x86_64／LinuxKit 7.0.14で確認した。Rust 1.100.1。Linuxの検証は非rootでネットワークとcapabilityを無効にした。[実測JSON](../benchmarks/results/phase5-delta-sync.json)

| 試料 | 初回の新規書き込み | 更新の新規書き込み | 更新時の再利用 |
|---|---:|---:|---:|
| 両OSの共通試料。新版Basicは3,181,437 B | 3,150,330 B、45個 | 37,311 B、4個 | 42個 |
| OS間の交換試料。新版Basicは2,099,253 B | 2,100,454 B、32個 | 3,245 B、4個 | 28個 |

書き込み量は新規オブジェクトの格納長の合計で、マニフェストを含む。HEADと一時ファイルのI/Oは集計外。共通試料の更新は新版Basic全体を送る場合に比べて98.83%少なかった。ローカルでの単発実行は初回・更新の順にmacOSで271.2 ms・50.1 ms、Linuxで59.9 ms・60.3 ms。各回はCLI起動、完全検証、同期を含む。

Macで作成した初版をLinuxで取得し、Linuxで変更版を確定したストアをMacへ戻した。Linux・Macの取得結果は、初版・変更版とも元のBasicファイルに全バイト一致した。Macで同じ初版から同じ変更版を確定したときのマニフェストと差分の集計はLinuxと一致した。共通試料では、旧版の0.1 CLIで初版・新版と、Snapshotの第1世代から復元したBasicを検証した。辞書付きBasicも元ファイルと全バイト一致した。

## 中断・競合・異常系

- 両OSで4個の新規オブジェクトの書き込み直後、HEAD確定前にプロセスを停止した。旧版を取得でき、確定前のマニフェストの指定は拒否された。再試行は追加0 Bで確定し、新版も完全検証できた。
- 同じHEADに対する書き手2件と、同じ出力先への取得2件は、いずれも一方が成功し、もう一方は競合として拒否された。破損と欠落、既存パス、リンク、古いHEAD、格納ハッシュは有効だが構造が不正なマニフェストなど、異常系14件を両OSで拒否した。暗号化済み入力も別項目で拒否した。
- macOSでfmt、既定・全機能のClippy、releaseビルドが合格した。RustのテストはmacOSで既定61件、全機能62件、既定機能なし59件、Linuxで既定59件が合格した。独立起動用のHTTP TLS試験は各構成で1件除外した。既存のローカルRustSecデータベースでRust依存312件を調べ、該当0件だった。

差分同期の対象はBasicとSnapshotの選択世代。未完了のSnapshotは復旧後に同期する。ローカルストアには平文と履歴が残る。未参照オブジェクトが増えた場合は、確定履歴だけをコピーする `sync compact` を使える。Windows x64の固定NTFSでは差分同期の追加検証6群に合格した。[ストア整理](phase5-sync-compaction.md)・[Windows実機の結果](#windows実機での追加検証)

後続の実サービス試験では、Cloudflare R2の専用非公開バケットで条件付き更新、再試行、Basicへの復元を検証した。運用中のストア全体の容量管理、AWS S3実サービス、電源断からの復旧は未検証。[R2実サービス検証](phase5-r2-sync.md)

## 再検証

```sh
cargo build --workspace --release --locked --offline
python3 -B tests/phase5/delta_sync.py target/release/aiarc \
  --legacy-cli "$LEGACY_AIARC" --json target/phase5-delta-sync-results.json
```

`LEGACY_AIARC` は各OS用のBasic 0.1 CLIを指定する。証跡ZIPにはmacOS・Linuxの実測、ソースと検証ログのハッシュ、交換用の合成アーカイブ、確定済みストアと手順を収録した。ZIPのSHA-256は `f103a0fedda517ef74adbe7aa4e6e1e495bf02251c27f220df209e92a70a8fef`。

## Windows実機での追加検証

2026-12-08にWindows x64実機（OSビルド `10.0.22631`）のローカル固定NTFSで6群すべてに合格した。Mac製の初版をWindowsで復元し、現行版と旧版CLIで完全検証した。Windowsが更新したストアをMacへ戻し、新旧のBasicを対応するアーカイブと全バイト照合した。新版の原本3件も一致した。同じ更新をMacで再実行すると、Windowsで確定したマニフェスト、差分の集計、ストアの全36オブジェクトが一致した。[実測JSON](../benchmarks/results/phase5-delta-sync-native.json)

| 項目 | Windows／NTFSの結果 |
|---|---|
| 新版全体のファイルサイズ | 2,099,246 B |
| 差分更新の新規書き込み | 3,238 B、新規4個・既存28個を再利用。新版全体のサイズ比で99.85%減 |
| コミット前に停止した更新の再試行 | 追加0 B、32個を再利用 |

書き込み量は新規オブジェクトの格納長で、マニフェストを含む。競合試験では、同じHEADに対する更新と同じ出力先への取得が、それぞれ1件成功・1件拒否だった。既存先への書き込み、NTFSジャンクション3箇所、オブジェクトの欠落・破損、マニフェストの破損の計8件を拒否した。4個の新規オブジェクトの格納後、HEADの確定前に書き手のプロセスを停止すると、旧版を取得でき、未確定マニフェストは拒否された。再試行では新版の完全検証まで成功した。

証跡ZIPはWindowsから受け取った結果ZIP、キットのマニフェスト、Macでの照合結果を収録している。SHA-256は `dd3e1b147d6f7b16c7b280479ddfdcf463e0a933e28876adf4b463e657aff779`。

### 実機検証の再実行

キットはCLIとPythonを同梱し、一般ユーザー権限で `%LOCALAPPDATA%` 下の新しいフォルダーを使う。今回のキットは17,914,549 B、SHA-256は `2b72c1ccdec415ddb63754a3d0fbc4969648d37fb1559bc6a2e300ef7097c315`。キット76ファイルのチェックサムはMacで確認した。

キットを再現する場合は、実機証跡の `SOURCE_SHA256SUMS` に一致する当時のソースとCLIを使う。

```sh
python3 -B tests/phase5/windows_delta_sync_package.py
```

生成した `target/phase5-delta-sync-native/windows-kit` フォルダーをWindowsにコピーし、中の `START-DELTA-SYNC.cmd` を起動する。終了時に選択される `delta-sync-…-results.zip` 1個をMacへ戻し、そのパスを `RETURNED_ZIP` に設定する。Mac側ではWindows製Basicを原本と照合し、返されたストアから新旧のBasicを取得する。初版のストアにMacで同じ更新をかけた結果も照合する。

```sh
python3 -B tests/phase5/windows_delta_sync_return.py "$RETURNED_ZIP" \
  --kit target/phase5-delta-sync-native/windows-kit/delta-sync-kit.zip \
  --json target/phase5-delta-sync-native/verified.json
```
