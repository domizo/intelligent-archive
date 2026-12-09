# AI Direct Access　実装・検証報告

2026-12-09。既存のBasic 0.1をそのまま読み、許可されたAIホストから概要・検索・原本の一部を取得できる。追加開発はDA-0〜DA-4の5/5工程完了（100%）。macOS、Linux、Windows実機の固定NTFSで直接アクセスと私有索引の作成・検索を確認した。DA-T18の根拠付き回答はローカルMCPホストと実モデルで確認した。実Codexからのツール呼び出しと、同モデルを `codex exec` で動かした際の制約は下表に記録する。配布工程P5-131は保留中。[工程表](status.md#ai-direct-access)・[追加指示書](../spec/Intelligent_Archive_AI_Direct_Access_Addendum.md)・[ADR 0039](adr/0039-ai-direct-access.md)

## 着手時点と実装

着手時はmainにコミット履歴がなく、既存ソースと検証資料は未追跡だった。Cargo.lock、Core・各Reader、0.1〜0.3仕様、固定ベクトル、Phase 3の索引とMCP、3 OSのCIを照合した。変更前にmacOSのworkspaceテスト67件が成功した。

| 追加要件 | 着手時点 | 対応 |
|---|---|---|
| DA-R01・02 | Basicの一覧・属性・範囲読込は実装済み。MCPのテキストは主に格納済みセグメント向け | 共通Readerの二分探索、Raw/Zstd/辞書、BLAKE3、検証済みLRUを再利用。原本UTF-8と出典をSDK・MCPに接続。 |
| DA-R03・09 | 部分読込・計測あり。AI単位のデコード量、累積量、結果に対応した実測は不足 | チャンク処理前に予算を検査。メタデータと索引、物理DATA、デコード、キャッシュ、論理走査、実MCP出力量を個別に検証。 |
| DA-R04・07 | L0〜L5、ファイルIDと原本digestは既存。Basicに動的Bootstrap、元テキストのlocatorが不足 | 検証したDirectoryとMETADATAからL0を作る。利用できる能力、出典、実読範囲、部分検証かどうかを返す。 |
| DA-R05 | FTS5、日英検索、検索経路、選択式の内蔵索引は実装済み。索引のないBasicで原本リテラル走査と外付け索引が不足 | 明示的なscopeと予算のある走査、私有 `.iaidx` の新規発行・失効判定、要求別coverageを追加。旧CLIの `index --output` と既存モデルも維持。 |
| DA-R06・08 | 公式rmcpのstdio、起動時の許可リスト、単一呼出し上限を備えた9ツールあり | `get_bootstrap` と `get_context` を加え計11ツール。ハンドル固定、リンク拒否、opaque cursor、累積予約、キャンセル、構造化エラーと応答サイズ制限を追加。 |
| DA-R10 | CLIの `intelligence`, `mcp` はoptional | 同じfeatureを使用。追加の外部パッケージ版は0。Basicの通常依存にSQLite、MCP、HTTP、モデルは入らない。 |

ワイヤ形式の変更はない。旧Basic固定ベクトルのSHA-256は `1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf`。索引のない状態で `docs/a.txt` から `hello\n` を取得できた。旧Preview・Intelligence・辞書・スナップショット・暗号化の既存試験も維持した。MCPの入口は0.1で、0.2・0.3には従来の専用CLIを使用する。[公開APIと制限](../spec/ai-access.md)・[固定ベクトル](../fixtures/basic-0.1.aiarc)

## 受け入れ試験

| 試験 | 観測した結果 |
|---|---|
| DA-T01・02 | 旧Basicを変換せずに属性・テキスト・範囲を取得。計測Readerでopen、inspect、list、Bootstrapの原本DATA・デコードは0 B。 |
| DA-T03〜06 | 複数・反復・境界・空・末尾、Raw/Zstd/辞書、UTF-8・BOM・CRLF・長い行を確認。対象チャンクの破損、ディレクトリ、巨大範囲・overflow、不正文字を拒否。破損箇所と独立した範囲は取得でき、失敗結果はキャッシュに入らない。 |
| DA-T07 | 属性、日英リテラル、unicode61・trigram・短い日本語の各経路を原本と照合。64 KiB窓にまたがる日本語と検索語、部分走査、索引範囲外、重なったFTSセグメントを確認。 |
| DA-T08 | 旧世代・破損・公開権限の広い索引を拒否。macOS・Linuxで索引を実際に書いている子プロセスを4,096 Bのファイル上限で強制終了（SIGXFSZ）。一時出力0件、原本SHA不変。再実行で49,224 Bの索引を正常発行し、3回目の実行がその索引を保持した。 |
| DA-T09・10 | 実stdioのinitialize・ツール取得・呼出し、許可外ID、ホストパス・リンク、不正セレクタ・未公開ツール等の拒否。11個の入力Schemaと主要5種類の実応答をローカルのJSON Schema検証器で確認。 |
| DA-T11・12 | 最大256 KiBの原本をBase64往復。実フレーム上限、縮小した累積予算、同時予約・失敗課金、期限、原本変更または書込み拒否、偽造・別アーカイブ・別prefixのカーソル拒否を確認。固定シードの範囲64件、カーソル変異64件、未知引数64件、scope違い2件をmacOS・Linuxで追加確認。 |
| DA-T13・14 | 合成テキスト中の命令はデータとして取得。macOSでテスト用作業ディレクトリの一時的なエントリ変更もvnode通知で監視し、MCP実行中は0件。入力アーカイブの前後SHAが一致した。監視範囲は当該ディレクトリ。AIホストが不信文に従う危険は別途残る。 |
| DA-T15・16 | SDK・CLI・MCPで範囲・digestを突合。CLIのBasic、既定機能なし＋intelligence、既定機能なし＋mcp、既定＋mcpをローカルビルド。mcpはintelligenceを含む。Wasm32のCoreも既定機能なしでコンパイル成功。 |
| DA-T17 | 2種類の1 GiB合成原本、1,028通常ファイルで下表の結果。時間目標、部分I/O・応答・原本保護の各判定に合格。 |
| DA-T18 | 実Codex app-serverの一時登録でBasicのBootstrap→検索→原本テキスト・範囲照合が成功。別のローカルMCPホストとgpt-oss-20bでも根拠付き回答を確認した。追試では `codex exec` と同モデルのResponses API互換性をローカル中継で補い、既存Basicの `docs/a.txt` を自ら検索して値 `hello` と原本範囲 `[0,6)` を正答した。[原因・追試と証跡](codex-local-model.md) |

[ReaderとUTF-8試験](../crates/aiarc-intelligence/tests/access.rs)・[検索試験](../crates/aiarc-intelligence/tests/direct_search.rs)・[中断試験](../tests/direct_index_interrupt.py)・[stdio・Codex・モデルの証跡](../benchmarks/results/ai-direct-mcp.json)・[回帰・監査の結果](../benchmarks/results/ai-direct-validation.json)

## 性能

Apple M3 Max、128 GiB RAM、macOS 26.6.2、ローカルAPFS、Rust 1.100.1のRelease。各集合には日本語を含む文書とコード、5.5 MBの長いテキスト、実バイトを書いた1 GiBのバイナリがある。反復集合は同じ1 MiBを繰り返し、非反復集合は連続する決定的な疑似乱数を使う。いずれも論理合計1,079,280,773 B。warmは1回の準備後に実MCPクライアントから25回計測し、小さい順で24番目をp95とした。coldは新しいReaderで、OSのディスクキャッシュは消去していない。

| 指標 | 反復集合 | 非反復集合 |
|---|---:|---:|
| アーカイブ実サイズ | 1,310,104 B | 1,074,651,557 B |
| ユニークチャンク | 1,054 | 14,508 |
| Basicを開くための読込 | 134,511 B | 870,268 B |
| open・一覧・Bootstrapの原本DATA | 0 B | 0 B |
| 属性検索 p95 | 0.273 ms | 0.248 ms |
| ローカル索引の全文検索 p95 | 0.226 ms | 0.210 ms |
| Basicの64 KiB原本取得 p95 | 0.449 ms | 0.469 ms |
| BasicのMCPプロセス最大RSS | 12.45 MiB | 13.67 MiB |
| 索引付きMCPプロセス最大RSS | 15.91 MiB | 16.78 MiB |
| 索引作成・公開の経過時間 | 47.438 ms | 28.799 ms |
| 比較用のCore全展開 | 858.848 ms | 1,536.693 ms |

非反復集合での初回4 KiB、64 KiB、1 MiB取得に必要な原本DATAは89,102 B、155,338 B、1,100,094 B（順に1・2・13チャンク）。同じ範囲の再取得ではいずれもDATAが0 Bだった。圧縮テキストの64 KiB取得では格納86 Bから2チャンク計524,288 Bを検証・デコードした。格納バイト数とメモリ内での処理量にはこの差がある。

索引は両集合とも303,176 B。1,026ファイル・38,949 Bの原本を読んで作り、巨大テキスト1件をサイズ上限、バイナリ1件を未対応としてcoverageに記録した。索引付き検索の原本DATA・デコードは0 B。BasicのBootstrapは2,025 B、64 KiBの原本取得はMCPフレーム88,688 B。原本55 Bの `src/auth.py` に限定した日本語リテラル検索は55 Bを走査し、`紫水晶` を `[32,41)` で返した。全展開は別プロセス・別ディレクトリで全ファイルのSHA-256まで比較した。

時間はこのMacの合成データでの実測。10 GiB・100 GiBでの上限、他OSでの処理時間は未測定。[計測スクリプト](../benchmarks/direct_access.py)・[反復集合の結果](../benchmarks/results/ai-direct-access.json)・[非反復集合の結果](../benchmarks/results/ai-direct-unique.json)

## 品質ゲートと残件

- macOSはworkspaceの既定79件、全feature 81件、既定機能なし77件が合格。各構成で通常除外されるTLSの1件はmacOSでローカル一時CAを用いて単独で合格。`fmt`、Clippy（既定・全feature）、Releaseビルドが終了0。既存の `protect search` は日英・原本照合3件、認証失敗の拒否4件、解錠前の条件拒否2件に合格。Finderの既存検証6サンプル、Quick Lookスナップショット48件、アプリモデル16件も合格した。実配布版のFinder再インストールは対象外。
- LinuxはローカルのDebian Bookworm x86_64コンテナを無通信で実行。全feature 77件合格、通常除外1件。実stdio、私有索引・原本照合、強制中断・再実行も成功。Linuxの実行時間は性能比較には用いていない。
- Windows x64実機の固定NTFSで、SDK 2/2件・検索5/5件が合格。49,224 Bの私有索引を作成し、実際のMCP経由で全文検索できた。旧Basicの `docs/a.txt` は `hello\n` と一致した。Bootstrapと準備済み索引の再検索で原本DATAの読込・デコードはともに0 B。検査対象の3アーカイブは前後のSHA-256が一致し、そのフォルダーへの追加出力は0件だった。
- 返却ZIPのSHA-256は `e4f5bf9e713a7f17f6af30c96b49dc3c387b8537c6ee6082c4df4d3667a51e5e`。Macでテストログ、CLI・テスト実行ファイル、固定アーカイブ2件を送付キットと再照合した。同じ合成原本からMacで独立にアーカイブを作り、`src/auth.py` の「署名」はバイト範囲 `[0,6)`、`authenticate` は `[39,51)` で、パス・範囲・原本BLAKE3のすべてがWindowsの検索結果と一致した。[受領時の照合結果](../benchmarks/results/ai-direct-validation.json)
- 同じWindows版をWineでも検査した。SDK 2/2件、検索3/5件が成功。Wineでは残る2件の作業先にEveryoneの許可が残り、正常系の試験で私有索引の公開を拒否した。[Wineの結果](../benchmarks/results/ai-direct-windows-wine.json)
- 新規の要求ファズは最終ソースで655,263回、従来のCoreは806,473回、Intelligenceは703,974回を完走。ローカルRustSec DB 1,627件と照合し、workspace 312依存・fuzz 87依存とも該当0件。`cargo deny` のadvisories・bans・licenses・sourcesは合格し、既存の重複バージョン警告10件が残った。ロック済みパッケージの追加・版変更は0件。
- `codex exec` と `gpt-oss-20b` は、名前空間付きMCP定義を変換するループバック中継で検証した。macOSの日常利用コマンドは、アーカイブを1件指定してCodexと中継を起動する。[起動・停止手順](codex-local-usage.md)・[原因と比較試験](codex-local-model.md)

## 再現

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --all-features --locked -- -D warnings
cargo test --workspace --locked
cargo test --workspace --all-features --locked
cargo test --workspace --no-default-features --locked
cargo build --workspace --release --locked
cargo build --release --locked -p aiarc-cli --features mcp
cargo build --release --locked -p aiarc-intelligence --example direct_index_io -p aiarc-core --example io_probe
python3 -B crates/aiarc-mcp/tests/stdio.py target/release/aiarc
python3 -B tests/direct_properties.py target/release/aiarc
python3 -B tests/direct_index_interrupt.py target/release/aiarc  # macOS / Linux
# jsonschema 4.xがインストールされたテスト用Pythonで実行
python3 -B tests/direct_schemas.py target/release/aiarc
# macOS、Python 3.10以上。出力先には測定用のパスを指定する
python3 -B benchmarks/direct_access.py target/release/aiarc target/release/examples/io_probe target/release/examples/direct_index_io target/direct-measurement.json --layout unique
```

測定したmacOS CLIのSHA-256は `66f0b7a07ea13ce5b15453b30407a795001aec9a7678eb87b3c82df0fc4e1fb6`。Windows x64 CLIは `d3dbf06249ff12e04dd444fa3090f107971dc9288b238fc22902eeab1a926e0d`。いずれもローカル検証用。
