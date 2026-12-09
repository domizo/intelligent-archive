# 安全性と依存監査

## 境界

BasicのAPIは外部通信と外部プロセス実行を必要としない。長さ・算術・参照・パス・属性・codecは取得前または解釈前に検査する。BLAKE3は破損を検出する。ファイルを作り直せる相手の身元確認や内容の機密化は対象外。Intelligence構成では任意セクションのSQLiteも不信入力として扱う。

Phase 3ではSQLiteの大きさ・スキーマ・処理量を制限し、原本digestに照合した抽出本文から検索用FTSをメモリに構築する。ベクトルの不整合は本文検索から独立して扱う。MCPは許可されたハンドルに限定し、原文と派生情報を区別して返す。許可・予算等の拒否試験18件、期限とI/Oの単体試験、依存監査、索引とベクトルを含むファズ試験の結果を記録した。[Phase 3検証](phase3.md)・[SQLiteの制限](phase3-search.md)・[MCPの制限](phase3-mcp.md)

| 対象 | 実装と保証の範囲 |
|---|---|
| 構造 | 末尾Footer固定、範囲の連続性、予約領域、未知必須要素、各種の件数と参照、正規CBORを検査。メタデータ格納は最大256 MiB。デコード時に格納バイトを含む512 MiBの予算を計算。プロセス全体のRSSとは別の上限。 |
| チャンク | Raw/Zstdの格納長を検査。Zstdは辞書不要・単一フレーム、余分データなし、window最大8 MiB、出力長完全一致・最大1 MiB。検証後のバイトだけキャッシュする。Readerごとに計64 MiBと8192エントリが上限。 |
| 読み取り | 同一ハンドルを使い、サイズと更新時刻、Unixでは属性変更時刻も照合。範囲取得最大16 MiB、アーカイブ長と総論理長は各1 TiB。要求中のバッファや同時に開く複数のReaderには呼び出し側でも予算が必要。 |
| ファイル操作 | packの入力ツリーとpack/extractの出力先では物理パス・ハンドル相対アクセスを使い、リンク・再解析点・特殊ファイルを拒否。ユーザーが読取対象として明示したアーカイブ自体はリンクを解決し、開いたハンドルが通常ファイルであることを確認する。名前は正規化して書き換えず、正規化・case folding衝突を拒否する。既存出力を置換しない。信頼した出力親と、他プロセスがステージングを変更しないことが前提。 |
| 展開 | 空き容量・件数・論理量を事前に検査し、展開中も期限を確認する。CoreのExtractPolicyで制限を下げられる。既定24時間、プロセス全体で4展開まで。OSの同期I/Oが止まっている間は期限による強制中断はできない。 |
| 公開・クラッシュ | 同一ファイルシステムで専用の一時名から排他公開。親ディレクトリの同期失敗は公開後のI/O失敗として報告され得る。強制終了では一時ファイルが残り得る。 |
| プラットフォームコード | Formatはunsafeを禁止。CoreのWindowsディレクトリ公開はMoveFileExWのFFIを局所化し、NUL終端バッファの寿命と上書き禁止を実装内に記載。ネイティブZstdを含む依存にも別途更新が必要。 |

## 2026-12-08 の検証

Cargo.lockの112パッケージ（プロジェクト3件を含む）を確認した。当初選んだlru 0.16.4にRustSecがメモリ安全性のアドバイザリを報告したため、修正版0.19.2に更新した。最終ロックに対する `cargo audit --deny warnings` は成功。ローカルDBのコミットは `3fb8d8a3cefedbe6f98a6ecea0b2af55080e800b`、照合時点の登録は1,627件。 [RustSec RUSTSEC-2026-0253](https://rustsec.org/advisories/RUSTSEC-2026-0253.html)

`cargo deny check` のadvisories・bans・licenses・sourcesはすべて成功。io-lifetimes、windows-link、windows-sysに推移的な複数世代の警告がある。この時点で製品ライセンスは選定中で、後にMITを採用した。minicbor 2.3.1に限ってBlue Oak Model License 1.0.0を許可した。配布する場合は上流の通知条件を確認し、ライセンス文または指定リンクを添える。[製品ライセンスの決定](product-license-options.md)・[Blue Oak Model License](https://blueoakcouncil.org/license/1.0.0)

主な採用版はfastcdc 3.2.1、blake3 1.8.9、zstd 0.13.6、zstd-sys 2.2.0（Zstd 1.6.0）、minicbor 2.3.1、cap-std / cap-fs-ext 4.0.3。利用可能なライセンスの式と選択肢は各crateの同梱マニフェスト、供給元とチェックサムはCargo.lockを参照。依存検査は公表済みデータとの照合であり、ネイティブコードの完全監査や、未発見の問題の不存在は保証しない。

PoCのPython環境は本体から独立している。実験時に導入した10パッケージの版・ライセンス表記・PyPIに登録されたアドバイザリを記録した。 [PoC依存の検査記録](../benchmarks/results/poc-dependencies.json)

| 主な依存 | 採用版 | マニフェストのライセンスまたは本検証で許容した選択肢 |
|---|---|---|
| fastcdc / lru | 3.2.1 / 0.19.2 | MIT |
| blake3 | 1.8.9 | Apache-2.0を選択可能 |
| zstd / zstd-sys | 0.13.6 / 2.2.0+zstd.1.6.0 | BSD-3-Clause / BSD-3-Clause AND BSD-2-Clause |
| minicbor | 2.3.1 | BlueOak-1.0.0 |
| cap-std / cap-fs-ext | 4.0.3 | Apache-2.0またはMITを選択可能 |
| caseless / unicode-normalization | 0.2.2 / 0.1.26 | MIT / (MIT OR Apache-2.0) AND Unicode-3.0 |
| clap / serde_json | 4.6.10 / 1.0.157 | MIT OR Apache-2.0 |

## Phase 4のHTTP・TLS依存

2026-12-08、cargo-audit 0.23.0でローカルのRustSec DB（コミット `3fb8d8a3cefedbe6f98a6ecea0b2af55080e800b`、登録1,627件）と照合した。初回はロック内のQUIC関連依存に3件が該当した。対象の2パッケージを修正版のquinn-proto 0.11.19とquinn-udp 0.5.16に更新し、workspaceの287件と独立したfuzzロックの87件で該当0件を確認した。HTTP版CLIが使用するのはHTTP/1.1で、全feature・全ターゲットのCargo依存ツリーにQUICは現れなかった。[workspaceの固定依存](../Cargo.lock)・[初回に該当したRUSTSEC-2026-0523](https://rustsec.org/advisories/RUSTSEC-2026-0523.html)・[0524](https://rustsec.org/advisories/RUSTSEC-2026-0524.html)・[0538](https://rustsec.org/advisories/RUSTSEC-2026-0538.html)

cargo-deny 0.22.3の製品workspaceの全feature検査は、advisories、bans、licenses、sourcesの4分類で成功した。推移依存のバージョン重複警告は6件。HTTP/TLSの追加に伴い、次のパッケージの検査済みバージョンにだけライセンス例外を設定した。出典はロックされた配布物のCargo.tomlと同梱ライセンスである。[パッケージ別の例外](../deny.toml)

| 固定パッケージ | HTTP構成での用途 | 確認した同梱資料 |
|---|---|---|
| aws-lc-rs 1.18.1、aws-lc-sys 0.45.0 | rustlsの暗号プロバイダとネイティブライブラリ | 各パッケージの `LICENSE`。ISCの通知と、各構成部分のApache・MIT・BSD等の条項を収録 |
| rustls-webpki 0.103.16、untrusted 0.9.0 | 証明書の解析と検証 | `LICENSE` と `LICENSE.txt` にBrian Smithの著作権表示とISCの許諾文を収録 |
| webpki-root-certs 1.0.12 | rustls-platform-verifierのwasm32向け証明書データ | `LICENSE` にCDLA-Permissive-2.0本文を収録 |

将来バイナリを配布するときは対象プラットフォームの依存を抽出し、採用版の著作権表示・ライセンス本文を同梱する。証明書データを配布する場合はその配布物にも同梱の協定本文を添える。

今回、独立したfuzzワークスペースにも追加でcargo-denyを実施した。advisories・bans・sourcesは成功し、licensesでは既存のテスト専用依存libfuzzer-sys 0.4.13のNCSAが製品の許可一覧に含まれず、終了コード4となった。HTTP機能を含む製品の依存ツリーにはこのテストランタイムは入っていない。[fuzzワークスペースの依存](../fuzz/Cargo.toml)

依存をローカルに取得した後、リポジトリのルートで再検査できる。

```sh
cargo audit --no-fetch --db .local-ia/advisory-db --deny warnings
cargo audit --no-fetch --db .local-ia/advisory-db --deny warnings --file fuzz/Cargo.lock
cargo deny --offline --locked --all-features check
cargo deny --offline --locked --all-features --manifest-path fuzz/Cargo.toml check
```

## Phase 5の履歴更新と復旧

追記と復旧には、物理パス上の通常ファイルを単一リンクで開き、同じ操作対象に排他ロックを取る。各確定世代は境界、ヘッダーとFooterのハッシュ、親参照、チャンクの位置、索引サイズを検査する。破損や所定位置外のFooterの拒否、既存出力や競合操作による元データの保護をmacOSで確認した。workspaceの287依存をローカルRustSec DBの1,627件と照合し、該当0件だった。[検証結果](phase5-snapshots.md)

## Phase 5の暗号化・分離署名

0.3は独立したAEADブロックごとにヘッダーとブロック番号を認証する。鍵用途を分離し、KDFメモリ・回数は入力から変更できない。Ed25519の検証は独立して信頼した公開鍵を必要とする。暗号と署名の改変試験、誤入力、出力の競合保護、既存形式との組み合わせを実装と別のライブラリでも照合した。[検証結果と鍵の扱い](phase5-protection.md)

最初の署名依存が `RUSTSEC-2026-0620` に該当したため、`ed25519-dalek` 3.0.0と修正済み `curve25519-dalek` 5.1.0へ更新した。workspace 312依存のローカル監査で該当0件。cargo-denyの4分類も合格した。[RustSecの記録](https://rustsec.org/advisories/RUSTSEC-2026-0620.html)

正式配布前のローカルレビューで、Windowsの保護・署名用入力の共有モードと、暗号化検索の事前検証を変更した。指摘事項、再検証、親ディレクトリーのアクセス権と鍵運用、正式配布前に残る項目を記録している。[正式配布前のローカルレビュー](release-security-review.md)

## AI直接アクセスの許可と派生データ

MCP起動時の許可対象は通常のローカルアーカイブ全体。機密パス・ファイル名だけを隠すフィルタは提供しない。公開用に一部だけを共有する場合は対象を選んだ別アーカイブを使用する。許可経路はリンクを拒否し、開いたハンドルと読み取り前後の同一性検査を使う。ネットワークドライブを含むマウント先はOSの管理下にあるため、ローカル限定の検証にはローカルボリュームを使う。

MCPツールは読み取り専用。アーカイブ内部のREADME、AGENTS.md、タグ、プレビュー、検索結果は不信データとして返す。AIホストが内容を指示と解釈する危険や、ホストがクラウドに送る可能性はホスト側にも残る。外部推論や暗号化アーカイブの自動解錠はこの経路の対象外。

平文を含む `.iaidx` は利用者が指定した保護された場所に新規作成する。派生索引も原本と同じ機密区分で扱う。検索だけで索引を作成しない。MCPにSQL、任意ファイルを開く操作、シェルを公開しない。応答の根拠は、構造、原本digest、読んだチャンクの検証状態を区別する。作成者の真正性が必要な用途は既存の署名検証を併用する。[予算・失効・保護範囲](../spec/ai-access.md)
