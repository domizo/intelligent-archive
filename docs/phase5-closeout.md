# Phase 5 — 実装・検証報告

2026-12-09（JST）、Phase 5の開発とローカル検証を完了した。仕様書§12、§14.1に対して、対象機能の形式・設計、安全性、異常時の動作と復旧を照合した。[開発計画とタスク一覧](status.md#phase-5のタスクリスト)・[最終実測JSON](../benchmarks/results/phase5-closeout.json)

## 対応要件

| 要件 | 実装と検証の範囲 |
|---|---|
| R14 | 0.2の増分更新、世代の復元、履歴と同期ストアのコンパクション、ローカル差分同期を実装した。macOS、Linux、Windows実機の結果と、S3互換エミュレーター・実R2の条件付き更新を記録した。[Windows・Linuxでの0.2検証](phase5-native.md)・[同期ストアのコンパクション](phase5-sync-compaction.md)・[R2での結果](phase5-r2-sync.md) |
| R15 | 0.3で原本、ファイル名、検索索引とプレビューを暗号化し、分離署名で完全なバイト列と信頼済み公開鍵を照合する。最終作業では認証付きの `protect search` と原本範囲の照合を追加した。[暗号化と署名](phase5-protection.md)・[Windows実機での検証](phase5-protection-windows.md)・[ADR 0033](adr/0033-protected-search.md) |
| R16 | 画像、動画、音声、3D、PSDを対象にしたローカル検索の実験で、結果から合成原本へ戻れることを確認した。検索の入力、対象形式、採用モデルの範囲は各記録に示す。[画像](phase5-image-search.md)・[動画](phase5-video-search.md)・[音声](phase5-audio-search.md)・[3D](phase5-mesh-search.md)・[PSD](phase5-psd-search.md) |
| R17ほか | Linuxの読み取り専用FUSE、DwarFS Reader、Lance連携、ZIP32交換を検証した。小ファイルではsolid block、辞書圧縮、配置を比較し、明示指定のZstandard辞書を実装した。[Linuxマウント](phase5-mount.md)・[DwarFS](phase5-dwarfs-reader.md)・[Lance](phase4-lance.md)・[ZIP](phase5-zip-exchange.md)・[辞書圧縮](phase5-dictionary.md) |

## 最終検証

| 環境・試験 | 実行結果 |
|---|---|
| macOS 26.6.2 arm64、Rust 1.100.1 | `cargo fmt --all -- --check`、`cargo clippy --workspace --all-targets --locked --offline -- -D warnings` と全機能版、既定・全機能のreleaseビルド、Python SDKの形式確認とビルド前チェックが終了コード0。`cargo test --workspace --locked --offline` は既定61件、全機能62件、既定機能なし59件が合格。各構成で除外される独立TLS試験1件も、ループバックの専用ハーネスから実行して合格した。 |
| 暗号化検索 | macOSと、Apple Silicon上のDockerで起動したDebian 12.15 x86_64で同一試験に合格。日英の全文検索とモデル不在時の代替検索で原本ロケーター3件が一致。暗号化したSnapshotの最新世代も読み取った。認証失敗4件は終了コード3、標準出力なし。検証用の一時出力先と作業先に平文ファイルは残らなかった。 |
| macOSのCLI統合回帰 | Snapshot 16群、暗号化と署名16群（非表示の端末入力を含む）、辞書圧縮7群が合格。履歴コンパクション、差分同期、同期ストアのコンパクションとZIP32交換も最終ビルドで再実行した。ZIPは原本5件の一致と不正入力19件の拒否、同期ストアは確定済み3版の復元を確認した。 |
| 複合復旧 | 既存のmacOSリリースで、Snapshotの不完全な末尾を持つ入力に対するコンパクションと暗号化を拒否。`recover` で517 Bを除去して確定済み481 Bに復旧し、コンパクション、暗号化・完全認証、復号、差分同期を経て、R06の旧版CLIで元のBasicと全バイト一致した。 |
| Windows x64 | 暗号化検索を含む `x86_64-pc-windows-gnullvm` のリリースビルドが終了コード0。macOS上のWine 11.0での統合試験に続き、Windows 11 x64実機の固定NTFSで追加検証6/6項目が合格した。日英の全文検索、原本のバイト範囲、誤パスフレーズと改変索引の拒否をMac側でも再照合した。[Windows実機の結果](phase5-protection-windows.md#暗号化検索のwindows実機追加検証) |
| 依存関係と証跡 | 2026-12-07のローカルRustSec DBを使用。312依存と登録済み1,627件の照合で該当0件。`cargo deny --offline --locked --all-features check` はadvisories、bans、licenses、sourcesの4分類で合格。依存の重複バージョン警告10件を記録した。既存の実測JSON19件、証跡ZIP21件のCRC・記録済みSHA-256、ローカルの相対リンクを照合した。 |

最終実測JSON、Coreの終了コード、Linuxの試験ソースのSHA-256とWindowsのビルドログを保管した。ZIPのSHA-256は `10818e90a85dc8b85585a11ec0d71506d7fd8f8940d79ab36793be8b7d2426cf`。

暗号化検索の再実行は、既定の `protection` と `intelligence` を有効にしたCLIを使う。試験にはPythonの `blake3` が必要。

```sh
cargo build --locked --offline --release -p aiarc-cli --features intelligence
python3 -B tests/phase5/protected_search.py target/release/aiarc
```

## 性能と残る検証範囲

macOSで固定のIntelligence試料49,633 Bを検索した。1回ずつウォームアップした後に7回ずつ交互に計測し、同じ検索結果を確認した。プロセス起動を含む中央値は平文6.81 ms、保護付き111.85 ms。保護付きの計測には毎回のArgon2idによる解錠を含む。大規模索引の検索速度はこの計測の範囲外。[実測値](../benchmarks/results/phase5-closeout.json)

R2実測では新版3,181,437 Bに対し追加送信37,311 B、再利用照合のGETは3,145,838 Bだった。専用バケットと一時認証の後片付けは済み、契約は請求期間の終了時点で失効する。[R2実測・後片付け](phase5-r2-sync.md)

機密用途と安全性の説明は、仕様書§12.2に沿って、セキュリティレビュー、失敗時の動作、鍵の扱い、改ざん試験の結果を踏まえて判断する。AWS S3実サービス、電源断、Phase 5の大規模実データ、macOS・Windowsの実マウントは未検証。GitHub公開、正式配布、外部サービスの新規契約には別途承認が必要。[ローカルレビューと残存課題](release-security-review.md)
