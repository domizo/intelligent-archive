# Phase 3　AI・検索・MCPの実装と検証

2026-12-08、仕様書§10.7の完了条件5項目をローカルで確認した。選んだファイルを索引化し、日本語・英語で検索して、ヒットした箇所の原本バイトを取得できる。操作入口はIntelligence構成のCLIと読み取り専用MCP。検証済みのCLIのパスは `target/intelligence/release/aiarc`。導入・実行例は[利用ガイド](usage.md#ai用コンテキスト全文検索mcp)に掲載した。

## 完了条件

| 仕様書§10.7の条件 | 確認した結果 |
|---|---|
| BasicのAIなし互換 | Basic CLIの依存ツリーを照合。保管していたPhase 1・2のCLIが新しい任意セクションを読み飛ばし、同じ固定アーカイブをfull検証して原本 `hello\n` を取得した。 |
| 日英検索、原本参照、索引の失効・破損 | 英文・日本語・日本語2文字・コードの検索結果を原本のバイト位置と照合。欠落・失効・破損した索引では属性検索を利用でき、ベクトルだけが破損した場合は全文検索が通った。 |
| モデルなしの属性・全文検索 | Linux x86_64で外部ネットワークを無効にして検索・原本復元を実行。Macで作った英語ベクトル入りアーカイブもそのままfull検証し、日本語2文字を検索した。モデル欠落を応答に明示し、許可した代替経路で取得したテキストと原本範囲が一致した。 |
| MCPの読み取り権限・予算 | stdioで全9ツールを呼び出した。許可対象外・過大な要求など18件を拒否。最大の成功例は原本256 KiB、JSON-RPC応答350,247 B（上限512 KiB）。 |
| アーカイブ内の指示と出典 | 合成ファイル内の指示文をテキストとして返し、副作用の検査用ファイルが作成されないことを確認。実Codexクライアントが一覧→日本語検索→原本範囲取得を行い、派生テキストと原本が一致した。 |

Codex CLI 0.174.0-alpha.17の一時設定に登録し、検証後に登録解除を確認した。モデル推論ターンは0回。別途、macOSではIP通信を禁止したプロセスで実際のローカルEmbeddingを使い、検索語 `puppy` を含まない犬の説明文が意味・ハイブリッド検索でともに1位となった。実装にはSQLite FTS5、macOS Natural Language、公式Rust MCP SDKを使用した。[抽出・検索の設計](phase3-search.md)・[MCPの全ツールと通信試験](phase3-mcp.md)

ContextはL0のアーカイブ概要からL5の原本範囲までを扱う。UTF-8本文・Markdown・JSON・ソースを対象に、索引に含める内部パス、先頭を使う抽出型要約、モデルを個別に選べる。原本のBLAKE3、セグメント、原本位置、検索経路、索引に含まれた件数を返す。索引の再生成は既存ファイルを保ち、新しいアーカイブを排他的に作成する。[形式と互換性](../spec/ai-context.md)・[形式のADR](adr/0009-intelligence-section.md)・[モデル選択のADR](adr/0010-local-search-and-models.md)

## 回帰・安全性

| 環境・試験 | 結果 |
|---|---|
| macOS 26.6.2 arm64、Rust 1.100.1 | fmt、全ターゲット・全featureのClippy（警告をエラー化）、releaseビルド成功。workspaceテストは既定・既定機能なし・全featureで各46件合格。 |
| Linux x86_64、ローカルDocker、Debian bookworm | 全featureのworkspaceテスト44件合格。macOS固有のファイル操作試験2件が件数差。CLIによる8件の原本復元、MCP全9ツールと拒否18件も合格。 |
| Windows 11 x64実機、ビルド22631、固定NTFS | Mac製の英語ベクトル入りアーカイブをfull検証。英語・日本語のFTS、モデルがない場合のCLI・MCPでの拒否と代替検索、MCPでの日英両方の原本範囲照合に合格。Rustの全featureテスト実行ファイル13本はmacOSでクロスビルドし、今回のWindows実機試験はCLIとMCPを対象とした。[Windows実機での検証](phase3-windows.md) |
| 既存のmacOS連携 | 6つの合成試料でQuick Look用スナップショット48件、アプリモデルの検査11件合格。Finderの目視確認はPhase 2に実施。[当時の記録](phase2.md) |
| AddressSanitizer＋libFuzzer | Basic、Intelligence、SQLite、ベクトルの4シードを起点に61秒、1,700,281入力を処理。クラッシュ0件。最大入力64 KiB、観測ピークRSS 555 MiB。 |
| 依存監査 | 手元のRustSec DB（1,627 advisory）でworkspace 193、ファズ用87依存を照合し、該当する既知脆弱性は0件。`cargo deny` は4分類とも成功、推移依存のバージョン重複警告5件を記録した。 |

MCP固定試料では、開封は4回・569 B。原本DATAとSQLiteは各0 Bだった。概要・属性検索・一覧・個別属性は追加読み込み0 B、最初の本文系要求はSQLiteを1回・49,152 B読み、以降の全文検索は追加0 Bだった。これはCoreのReadAtで計測したアーカイブ読み取り量である。

ローカルの再実行は次のコマンドをプロジェクトのルートで行う。依存がキャッシュ済みの環境を想定する。モデルのあるMacでは意味検索を、モデルのない環境ではフォールバックを同じCLI試験で確認する。実Codexクライアント、ファズ、ベンチマークの個別手順はそれぞれの報告に掲載した。

```sh
cargo test --locked --offline --workspace --all-features
cargo build --locked --offline --release --target-dir target/intelligence -p aiarc-cli --features mcp
python3 tests/phase3/cli.py target/intelligence/release/aiarc
python3 crates/aiarc-mcp/tests/stdio.py target/intelligence/release/aiarc
```

## 性能と容量

Apple M3 Maxで日英の合成576ファイルを使用し、同じReaderと索引を開いて10件を返す9試行の中央値を測った。意味検索には英語300次元の384ベクトルを使い、クエリのEmbedding時間も含めた。

| 検索経路 | 実測 | 仕様目標 |
|---|---:|---:|
| 属性 | 0.0042 ms | 100 ms |
| 全文（日本語／英語） | 0.0422／0.0444 ms | 300 ms |
| 意味（英語） | 0.0925 ms | 1,000 ms |
| ハイブリッド（英語） | 0.1312 ms | — |

上表はRust APIの実行時間。初回索引ロードは3.55 ms、モデルを開く時間は8.37 msだった。アーカイブ容量はBasic 114,901 B、Preview 141,454 B、全文索引付き426,261 B、全文＋ベクトル付き889,109 B。4構成を各3回生成し、完成した12本すべてで576ファイルの原本が一致した。Float32厳密検索を基準にした48クエリのRecall@10はFloat16で1.0000、Int8で0.9875、USearch HNSWで0.9938だった。製品の初期方式はFloat32厳密検索とした。[測定条件・全結果・再実行方法](../benchmarks/phase3.md)

## 適用範囲と残る作業

- このMacで利用できたモデルは英語単語モデル。日本語の意味検索には対応するローカルモデルと別途の品質評価が必要。日英の全文検索は両方とも実測した。
- 初期索引の抽出予算は1ファイル256 KiB、合計4 MiB、8,192セグメント。PDF本文・Office・OCR等は未対応として件数に出す。10万ファイル・100 GB級での検索性能と実コーパスに対する関連度は未測定。
- Phase 4のHTTP RangeやSDKへ進む場合は対象範囲の承認が必要。GitHubへの公開、外部サービスの契約も別途承認事項。

Phase 3の計画進捗は6タスク中6件完了（100%）。[タスクリスト](status.md#phase-3のタスクリスト)
