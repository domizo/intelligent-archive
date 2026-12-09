# Phase 1 検証記録

検証日 2026-12-08 JST。macOS 26.6.2 arm64（Apple M3 Max、16コア、128 GiB RAM、APFS）、Rust/Cargo 1.100.1。開始時のディスク空きは約1.2 TiB。Linuxは同一マシンで起動したDocker DesktopのDebian Bookworm x86_64ユーザーランド。WindowsはWindows 11 Proビルド22631のx64実機、固定NTFS、PowerShell 5.1。Wine欄はmacOS上でWindows用PEを実行した過去の比較試験の結果。

## テスト対応表

### 小ファイル並行展開の検証（2026-12-08）

正式な性能試験と同じmacOSのrelease（SHA-256 `f1115f82636ae090c4f53d281e40b0605f2cc3e451c350b798677b6cadf50df4`）を使用した。直前のリリースも同じ入力で実行し、動作を照合した。

| 対象 | 結果 |
|---|---|
| 実CLIの全展開・選択展開 | 全1,635エントリ、選択98エントリのパス・内容BLAKE3・安全なmode・ナノ秒mtime・警告が期待値と一致 |
| 既存出力・競合・破損 | 展開中に同じ最終名が作られた場合はコード7で勝者の内容を保持。破損DATAはコード3。どちらも非公開の一時ディレクトリを片付けた |
| 展開中断 | ステージングで書き込み済みのデータを読んでからSIGTERMを送った。未完成の最終名は出現せず、既存ファイルを保持。強制停止直後は非公開の一時ディレクトリが1件残った |
| 互換性 | R06に保存したmacOS・Linux・Windowsのアーカイブを改善版のmacOS・Linuxでfull検証・展開し、すべて原本と一致 |
| 同期・スレッド障害（計装版） | 実行中の4ワーカーの1件にI/Oエラーを返し、全員終了・追加スレッド3本のjoin後にステージングが破棄された。子ディレクトリ同期と公開直前同期の失敗でも最終名は出現しなかった。公開後の親同期失敗では公開済みと報告し、全内容は原本と一致。スレッドの初回または2回目の起動が失敗しても、呼び出し元が引き継ぎ128ファイルが一致 |
| 品質ゲート | macOSは既定・既定機能無効とも26/26、オフラインのDebian 12 x86_64は両構成24/24。両環境でfmt・全ターゲットClippy・release成功。Windows x64向けに交差ビルドし、Wineで24/24。Windows実機での最終実行はR06時点 |
| 依存 | Cargo.lockに変更なし。既存のローカルRustSec DBでauditとdeny検査に合格 |

リリース版の性能試験と、専用ビルドでの障害注入は個別に実施した。物理的な電源断は未検証。 [正式測定の全試行](../benchmarks/results/parallel-extract.json)

### ローカルAPFSの展開改善後の追加検証（2026-12-08）

- macOSで64ファイルの部分展開を実行し、選択した全バイトと、親3階層を含む更新時刻・安全なmodeを照合した。先行する展開のステージング中に別の展開が同名の出力を公開する試験では、後から公開を試みた側が競合エラーで終了し、勝者の内容が残った。 [回帰テスト](../crates/aiarc-core/tests/filesystem.rs)
- 新旧ソースのコピーに同期処理の時間計測を加えた専用ビルドで、改善版のファイル、子ディレクトリ、ステージングルートの各同期にI/Oエラーを注入した。3条件ともCLI終了値5で、最終名とステージングの残留は0件。公開後の親同期にエラーを注入した場合は終了値5で公開済みと報告し、全内容が原本と一致した。全条件で既存の保護ファイルは元の内容を維持した。実際の電源断は試験対象外。
- macOSの改善版releaseで、R06に保存したmacOS・Linux・Windows作成の3本すべてが `verify --full` を通過し、全パスと全バイトが原本と一致した。既存のプロセス障害試験（pack時のサイズ制限・入力の変更・SIGTERM）も成功した。 [交換試験](../tests/exchange.py)・[変更前のR06記録](r06.md)
- 同じreleaseでB01を展開し、ステージングに256件中2件のファイルが現れ、実データを読める段階でSIGTERMを送った。最終名は出現せず、既存ファイルの内容も保持された。強制終了直後には設計どおり一時ディレクトリが1件残り、試験終了時に検証用の親ごと片付けた。

| 改善後のソースでの検証 | 結果 |
|---|---|
| macOS arm64 / APFS | fmt・全ターゲットClippy・release成功。既定構成26/26、既定機能無効26/26 |
| Linux x86_64 / Debian 12 | オフラインのローカルDockerでfmt・Clippy・release成功。両構成とも24/24。R06の3 OS作成物の受け取り、全件復元、既存の障害試験3件も成功 |
| Windows x64 向けビルド | macOSでreleaseを交差ビルドし、同じソースのテストをWineで24/24実行。Windows実機での前回の測定はR06の版 |
| 依存監査 | ロック済みのlibcをmacOSのマウントフラグ定数に使用。パッケージとバージョンの追加なし。既存のローカルRustSec DBで本体・fuzzの両ロックのauditと、本体のdeny検査が成功 |

実行ログ・Linuxの入力ハッシュと検証受領書・macOSの障害注入結果を同梱した。

### 当初のPhase 1検証

| ID | 実施項目と結果 |
|---|---|
| T01 | 空のアーカイブ・空ファイル・入れ子・空ディレクトリを復元。交換試料で全パス・原本の完全一致、ベンチマークで独立したBLAKE3照合に成功。 |
| T02 | 同一ファイルのchunk_idsが一致。先頭に追加した別ファイルは独自チャンクと共有チャンクを持ち、復元した全バイトが一致。 |
| T03 | 疑似乱数とゼロ列からRaw/Zstdが混在するアーカイブを作成。検査統計、full検証、原本照合が成功。 |
| T04 | 位置の異なるチャンク、同じチャンクの再参照、境界跨ぎ、EOF、長さ0、範囲外、整数上限を確認。生成した範囲を原本sliceと比較。 |
| T05 | 計測ReadAtでopen/list/statのDATA読込0。fixtureの境界跨ぎで要求した2チャンクのoffset・格納長だけを読み、繰り返し参照で追加I/Oがないことを確認。単一Reader・逐次の条件。 |
| T06 | 先頭・末尾、バージョン、予約領域、切詰め・余分な末尾を変えた試料で拒否を確認。 |
| T07 | セクションの重複・範囲・過大件数・checked演算・不正CBOR表現・親/参照の不整合を拒否。 |
| T08 | Raw/展開後digest、Zstd単一フレーム、余分データ、切詰め、過大window、出力長と宣言長の不一致を検査。内容サイズを宣言しない正しいフレームも検証。 |
| T09 | 移動成分・絶対パス・ドライブ・UNC・予約デバイス名・Unicode/case衝突を拒否。Unixのsymlink/FIFO、ステージングでの既存出力保護を確認。Windows実機の固定NTFSでも入力と出力親のジャンクションを拒否し、リンク先の既存ファイルを保持。親ACLの継承を確認。 |
| T10 | 入力内出力、既存出力を拒否。Windows実機でも同名出力にpackとextractをそれぞれ2プロセスで実行し、1件成功、他方は競合コード7。既存出力の内容を保持。読込中の入力mtime変更と、開いているReaderの元ファイル変更を検出。 |
| T11 | WriterへのStorageFull・Interrupted・WriteZero注入、実CLIのファイルサイズ上限とSIGTERM、選択展開中のデータ破損を試験。macOS・Linuxの中断試験では不完全な最終名の公開なし。SIGTERM後の一時名は残り得る。Windows実機で障害注入の単体試験が成功。実CLIのpack中断試験は初回失敗後の再実行で、ステージングファイルに書かれたデータを読んでから子を強制停止した。終了コードは−1、最終出力の公開はなく、保護ファイルの内容も一致した。 |
| T12 | 未知必須型・不明なセクションflagsを拒否し、未知任意型をinspectに表示。任意セクションの格納データを壊した場合、structureが通りfullが失敗することを確認。 |
| T13 | Formatと範囲のproptestが成功。libFuzzerで全体Reader、Directory、CBOR、パス、復号、範囲APIを直接呼ぶ。固定ベクトルと形式別シードを投入したmacOS最終runは121秒・4,502,922入力・終了0、クラッシュ0。入力上限16,384 B、単一プロセス。 |
| T14 | Rust Writerから独立して手組みした417 Bのfixture。RustとPythonの検査結果が一致。アーカイブSHA-256は `1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf`。 |
| T15 | **合格**。macOS arm64・Linux x86_64・Windows 11 Pro x86_64の各作成物を他の2 OSでfull検証・展開。全6方向で4ファイルの全2,097,196バイトと2ディレクトリが原本と一致。Windowsへの展開時にPOSIX権限と更新時刻の警告を記録。R06でも各OSでビルドしたCLIの作成物を交換し、作成元3通りとクロスOS6方向の計9通りの復元が一致した。 [R06の実行ログ](r06.md)・[NTFS試験の返却ZIP](windows.md) |
| T16 | 6コマンドのCLI契約、JSON成功/失敗、stdout/stderr分離、raw read、ページング、空の比率、引数の排他/組合せ、エラー終了を確認。人間向け一覧で不可視文字をエスケープし、JSON内のパスは原綴りを保持。 |

主な試験コードは [CLI契約](../crates/aiarc-cli/tests/contract.rs)、[Readerとcodec](../crates/aiarc-core/tests/reader.rs)、[ファイル操作](../crates/aiarc-core/tests/filesystem.rs)、[カーネル・プロセス障害](../crates/aiarc-core/tests/fs_faults.py)、[形式・プロパティ試験](../crates/aiarc-format/tests/wire.rs)、[ファズターゲット](../fuzz/fuzz_targets/parse_archive.rs)。

## 実行した品質ゲート

| コマンド | 実行結果 |
|---|---|
| `cargo fmt --all -- --check` | macOS / Linux / Windows 終了0 |
| `cargo clippy --workspace --all-targets --all-features --locked -- -D warnings` | macOS / Linux / Windows 終了0 |
| `run.ps1`（Windows x64・NTFS） | 再試験で5本のRustテスト24/24件と、pack中断を含む全11項目が成功。返却ZIPの受領書と双方向交換を厳格モードで検証した。 |
| `cargo test --workspace --locked` | macOS / Linux / Windows 各24件成功。CLI 2、Writer単体2、ファイル操作5、Reader 7、形式8 |
| `cargo test --workspace --no-default-features --locked` | macOS / Linux / Windows 各24件成功。製品独自のCargo featureは現在なし |
| `cargo build --workspace --release --locked` | macOS / Linux / Windows 各OSで終了0。Windows実機では x86_64-pc-windows-gnullvm |
| `python3 crates/aiarc-core/tests/fs_faults.py target/release/aiarc` | macOS / Linux 終了0。子プロセスはサイズ制限5、入力変更7、中断SIGTERM |
| `cargo +nightly fuzz run parse_archive -- -max_total_time=120 -max_len=16384 -rss_limit_mb=1024` | macOS 終了0。nightly 1.102.0、cargo-fuzz 0.13.2。直前の90秒指定runも終了0 |
| `cargo audit --deny warnings` / `cargo deny check` | 最終依存で終了0。fuzzの独立ロックも照合。詳細は [安全性・依存監査](security.md) |
| `python tools/inspect_fixture.py fixtures/basic-0.1.aiarc` | PoC用Python 3.10で終了0 |
| READMEの作成・一覧・読取・2種類の検証・展開・cmp | macOSで例を順に実行し、終了0 |

macOS/Linuxの相互運用試験では、Linux特有のディレクトリハンドルの扱いを修正した。R06では利用者指定のローカル3環境でビルド・テストとアーカイブ交換を実行した。CI定義のactionlintも終了0。GitHubホストのジョブは未実行。 [R06実行記録](r06.md)・[Linux検証詳細](linux.md)・[Windowsでの検証](windows.md)・[CI定義](../.github/workflows/quality.yml)

## Phase 2のmacOS実機試験

Swiftアプリ、Preview／Thumbnail拡張、Rust Coreの互換性・リソース制限、Finderでの目視結果を[Phase 2の検証報告](phase2.md)に記録した。Quick Lookへのシステム要求から概要が表示されるまでの5試行は中央値173.418 msだった。

## Phase 3のローカル試験

macOSでローカルEmbeddingと実Codexクライアントを、Linuxでモデル非搭載時のフォールバックを検証した。Windows x64向けのRustテスト実行ファイル13本はmacOSでクロスビルドした。[Phase 3完了条件と結果](phase3.md)

2026-12-08の追加試験では、Windows 11 x64実機の固定NTFS上でMac製のベクトル入りアーカイブをfull検証した。英語の `dog` はFTS5 unicode61、日本語の `鉱石の` はFTS5 trigramでヒットした。CLIとMCPの両方で、モデルのない意味検索が明示許可時にのみ英文の全文検索へ切り替わった。MCPでヒットの原本範囲を取得し、英文34 Bと日本語49 BがそれぞれMac側の原文と一致した。[試料・実機条件・返却証跡](phase3-windows.md)

## Phase 4のHTTP Range試験

macOSのローカルサーバーで部分取得・検索を含む40試行が成功し、ETag変更など16条件で期待どおり停止した。実TLSでは未信頼証明書の拒否と一時CAを使った範囲取得を確認した。[Phase 4検証記録](phase4.md)・[転送量と遅延](../benchmarks/phase4.md)

## Phase 4のPython SDK試験

インストールしたwheelで、macOSのCPython 3.10・3.12・3.14・3.15と、Linux x86_64のCPython 3.11を検証した。固定試料3形式の読み取り、日英の検索結果と原本位置、破損・変更・上限の扱いを照合した。[Python SDKの結果と再実行手順](phase4-python.md)

Windows 11 x64実機の固定NTFSでCPython 3.13.17にWindows用wheelをインストールし、18/18件が合格した。Macで作った試料から英語34 B・日本語49 Bの原本を取得し、Macの原文とバイト単位で一致した。モデル欠落時の拒否と明示的なフォールバックも確認した。[Windows実機での検証と測定値](phase4-python.md#windows実機での結果)

## Phase 4のWindowsビューアー試験

Windows 11 x64実機の固定NTFSで、ファイル選択、日本語と画像のプレビュー、行選択、ページ送り、絞り込み、Basic・空・破損入力を含むGUI試験10/10件が合格した。実機が生成したEXEを対応するRust DLLと組にし、画面2枚と実行ログをMacで再照合した。[再実行手順と試験結果](phase4-windows-viewer.md)

## Phase 4のWeb Reader試験

macOSのローカルChromiumでRust ReaderのWasmを実行し、13/13件合格した。RAWとZstandardの取得範囲はCLIと原本に一致した。8 GiBの疎アーカイブを開くときのDATA読み込みは0 Bで、6 GiBを超える位置から16 Bを取得した。[測定値・制限・再実行手順](phase4-web-reader.md)

## Phase 4のLance入出力試験

macOS arm64のローカル試験11/11件が合格した。PNG・JPEG・日英テキストの原本5件、5セグメント、Embedding 2件のfloat32計2,400 Bを、Lance入出力の前後で照合した。元アーカイブを移動した状態でLance束から復元し、再割り当て後のファイルIDで原本範囲を読み直した。改変7条件を拒否し、同時の出力要求2件は1件だけ公開された。[検証・再実行手順](phase4-lance.md)

## Phase 5の増分更新・スナップショット試験

macOS arm64/APFSのCLI統合試験16群がすべて合格した。0.2から書き出した0.1の旧版CLIでの検証、6箇所の切断、実際の追記中の強制終了、OS書き込み失敗、排他ロックと破損拒否を確認した。中断試験後の確定済み481 Bは試験前とバイト単位で一致した。[結果と再実行手順](phase5-snapshots.md)

Windows実機の固定NTFSとローカルLinuxのext4で、macOSとの交換4/4方向、旧CLIでの0.1読み取り8/8件が合格した。両環境で実際の更新プロセスを停止し、確定済み481 Bへの完全一致と再追記を確認した。[追加検証記録](phase5-native.md)

## Phase 5の暗号化・署名試験

macOSでCLI統合16群、Linuxでスモーク6群が合格した。独立実装で生成した0.3と分離署名をRust CLIで検証し、Rust CLIで作った暗号文と署名を独立実装で照合した。Basic、Preview、Intelligence、Snapshotの復号アーカイブは元とバイト完全一致した。[検証結果と再実行手順](phase5-protection.md)

Windows 11 x64の固定NTFSでmacOSとの暗号化・署名付き交換2/2方向と旧版CLIでの復元4/4件に合格した。NTFSのACL継承、中間・最終ブロックの認証失敗、同名出力の競合、Win32コンソールでの非表示入力を確認した。[Windows実機の検証結果](phase5-protection-windows.md)
