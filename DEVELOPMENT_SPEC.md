# Intelligent Archive — 開発指示書

既存BasicからのAI直接アクセスには[追加開発指示書](spec/Intelligent_Archive_AI_Direct_Access_Addendum.md)も適用する。追加タスクDA-0〜DA-4は§4・§6・§10を具体化し、既存のワイヤ形式を共用する。[開発状況](docs/status.md#ai-direct-access)

- 文書版: 1.0 / 2026-12-08
- 対象: Codex および開発担当者
- ステータス: 開発開始用の提案仕様（未実装・未ベンチマーク）
- 仮称: Intelligent Archive / 拡張子 `.aiarc` / CLI `aiarc`
- 初期バイナリ仕様: format 0.1（実験版。正式な互換性保証は v1.0 以降）

> **Codexへの最重要指示**: 本書を開発の基準とする。既存リポジトリの状態を確認し、Phase 0（比較検証）と Phase 1（可逆アーカイブのコア）を順に実装・検証する。Phase 1 の完了報告で一度区切り、Phase 2 以降は開発者の指示を受けて進めること。先行フェーズが不合格なら次へ進まない。未実装機能を実装済みと報告しない。設計、実測値、目標値を区別する。

## 目次

1. [目的と製品の定義](#1-目的と製品の定義)
2. [既存技術の再利用方針](#2-既存技術の再利用方針)
3. [製品要件と優先順位](#3-製品要件と優先順位)
4. [アーキテクチャとリポジトリ](#4-アーキテクチャとリポジトリ)
5. [Phase 0 — 技術検証](#5-phase-0--技術検証)
6. [Phase 1 — Coreとファイル形式](#6-phase-1--coreとファイル形式)
7. [CLIと共通API](#7-cliと共通api)
8. [安全性・信頼性](#8-安全性信頼性)
9. [Phase 2 — macOS・Quick Look](#9-phase-2--macosquick-look)
10. [Phase 3 — AI・検索・MCP](#10-phase-3--ai検索mcp)
11. [Phase 4 — クラウド・他言語対応](#11-phase-4--クラウド他言語対応)
12. [Phase 5 — 高度機能](#12-phase-5--高度機能)
13. [テストと性能評価](#13-テストと性能評価)
14. [開発プロセス・完了条件](#14-開発プロセス完了条件)
15. [参照資料](#15-参照資料)

---

## 1. 目的と製品の定義

### 1.1 ビジョン

ZIPの単なる高圧縮版ではなく、ファイルを可逆的に保管しつつ、人間とAIが必要な情報だけを取り出せる **Intelligent Data Container** を開発する。

重要なのは「圧縮した状態が、データの通常の利用状態になる」ことである。ここでいう「解凍せずに利用」とは、アーカイブ全体を通常のディレクトリに展開することが不要であるという意味であり、必要な圧縮ブロックの復号・展開処理は行う。

### 1.2 具体的な利用例

- Finderで数十GBの素材アーカイブを選択し、スペースキーでファイル一覧・代表画像・要約を確認する。
- ソースコードの複数バージョンをまとめて保管し、同一データを重複保存しない。
- Codex等にアーカイブの参照を許可し、MCPで検索、必要なファイルや一部範囲の読み取り、根拠の確認を行う。
- 画像生成用のプロンプト、画像、タグ、生成パラメータ、ライセンス等を一つのファイルで配布する。
- クラウド上の巨大アーカイブから、全体を取得せず必要な情報だけを取得する。

### 1.3 非目標

- 新しい圧縮・暗号アルゴリズムをゼロから発明すること。
- 初期段階からZIP・7-Zip・DwarFSの全用途で勝つこと。
- JPEG・MP4等の既圧縮データの大幅な可逆再圧縮を保証すること。
- 独自バイナリを添付するだけで、あらゆるAI製品が理解できることを保証すること。
- 初期段階からクラウドサービス、課金、同期、FUSE、AI推論を全部実装すること。
- OS固有のすべての属性（ACL、xattr、ADS、リソースフォーク、ハードリンク等）を初期版で完全復元すること。

### 1.4 必須設計原則

1. **Lossless**: 通常ファイルの原本バイト列は一切改変しない。派生データは別領域に保存。
2. **Random access**: 一覧表示に原本データを展開しない。個別ファイル・範囲読み込みは必要なブロックだけ処理する。
3. **Modular**: 圧縮・プレビュー・検索・AI・暗号化を分離。AI不要時は追加容量・AI処理時間を発生させない。
4. **Portable**: 単一ファイルをコピー・配布でき、基本Readerはクラウド・AIサービスに依存しない。
5. **Safe by default**: 外部アーカイブは敵対的入力として扱う。安全性を性能より優先する。
6. **Extensible**: 未知の任意拡張は安全に読み飛ばせる。未対応の必須機能は明確に拒否する。
7. **Evidence-based**: 圧縮性能・検索性能は測定値のみを公表し、目標未達や失敗も記録する。
8. **Open specification**: 将来、別実装でも読み書きできる仕様・テストベクターを提供する。OSS公開やライセンス付与の最終決定は開発者が行う。

## 2. 既存技術の再利用方針

### 2.1 競合・参考技術

| 技術 | 参考にする部分 | 直接再利用 | 採用しない部分・理由 |
|---|---|---|---|
| dotRAG | AI向けメタデータ、原本とEmbeddingの分離、Query Routing、MCP | 初期版ではなし | 公開仕様と実装の利用許諾は別。実装ソースの再利用許諾を確認できていないため、コード・バイナリ・仕様の文章をコピーしない。独自実装とする。 |
| DwarFS | ファイル・部分データの重複排除、ブロック配置、キャッシュ、類似データのグルーピング | 将来、互換読み込みにMIT対象のReaderを検討 | WriterはGPL-3.0系の対象（採用する版のSPDXを再確認）。商用配布を見据え、初期コアには組み込まない。C++依存を基本Readerに持ち込まない。 |
| Lance | Blobと属性の分離、選択的読み込み、検索、スナップショット、クラウド向け構造 | 将来のデータセット入出力にApache-2.0のSDKを検討 | テーブルは複数ファイルを管理するため、単一配布ファイルの基盤にはしない。基本Readerに大型データ基盤を依存させない。 |
| SQLite Archive | ファイルコンテナとしてのDB、メタデータ管理 | SQLite / rusqlite / FTS5 | SQLARそのものは採用しない。SQLARの単一ファイル行・Deflateベースではチャンク重複排除や独自コンテナを十分に表現しにくい。 |

参考にするのは設計思想であり、互換形式を実装する指示ではない。ライセンス情報は上流の採用するタグ・配布物・依存ライブラリで再確認する。GPLの商用利用が一律に禁止されるわけではないが、配布時の義務を避けるため本プロジェクトでは初期依存から外す。

### 2.2 推奨ライブラリ

| 領域 | 候補 | 導入時期 | 要点 |
|---|---|---|---|
| 圧縮 | `zstd` | P0/P1 | Zstandardフレームを利用。Raw格納も選択可能。 |
| チャンク | `fastcdc` | P0/P1 | 可変長分割。分割方式の変更はReader互換性と分離する。 |
| ハッシュ | `blake3` | P0/P1 | 原本・チャンク・メタデータの整合性チェック。署名や暗号化の代わりではない。 |
| 並列処理 | `rayon` 等 | P0/P1 | メモリと同時実行数を制限し、測定に応じて導入。 |
| エラー | `thiserror` / `anyhow` | P0/P1 | Coreは型付きエラー、CLIは文脈付与。 |
| CLI / JSON | `clap` / `serde` / `serde_json` | P0/P1 | 機械可読出力と人向け出力を分離。 |
| CBOR | `minicbor` 等 | P1 | ファイル仕様に従って明示的なエンコード・デコード。Rust構造体のメモリ表現を直書きしない。 |
| SQLite | `rusqlite` / SQLite FTS5 | P0（試作）/ P3 | 基本フォーマットの必須依存にはしない。検索DBは派生・再生成可能なセクションとする。 |
| キャッシュ | `lru` 等 | P1 | 件数だけでなく総バイト数で上限管理。 |
| テスト | `proptest`, `cargo-fuzz`, `criterion` 等 | P0/P1 | プロパティテスト・Fuzz・性能測定。 |
| macOS | SwiftUI / AppKit / QuickLookUI / QuickLookThumbnailing / UniformTypeIdentifiers | P2 | Rust Readerとの境界を薄くする。 |
| 画像等 | `image`、ImageIO、PDFKit、AVFoundation等 | P2/P3 | 信頼できないファイルに対しサイズ・時間制限。 |
| コード抽出 | Tree-sitter 等 | P3以降 | 言語ごとの抽出器、ライセンス確認。 |
| AI推論 | ONNX Runtime / `ort` 等 | P3 | ローカルモデルを任意で利用。モデル・重みのライセンスも確認。 |
| ベクトル検索 | Rustによる厳密検索、USearch等のANN候補 | P3以降 | 小規模では単純な厳密検索から。必要性を測定してANNを導入。 |
| MCP | 公式Rust SDK `rmcp` | P3 | stdioから開始。Codex互換性は実際に確認。 |
| HTTP | `reqwest` 等 | P4 | Range・条件付きGET・タイムアウト。 |
| Python | PyO3 / maturin | P4 | 共通Readerを再利用。 |
| 暗号化 | 監査されたAEAD/KDF実装 | P5または公開前 | 独自暗号禁止。 |

- Rust stableを利用。初回にMSRVと採用する依存バージョンを決め、`rust-toolchain.toml`・`Cargo.lock`に固定する。
- 不要なdefault featuresは無効化し、基本CLIにAI・FFmpeg・HTTP・SQLite等の不要な依存を入れない。
- `cargo deny` 等による依存ライセンス確認、`cargo audit` 等による既知脆弱性確認を導入する。ツール・データベース未取得時はその旨を記録する。
- フォーマット仕様とOSSライセンスは未確定。仮のLICENSEを無断で選択・公開しない。開発者の決定事項としてADRに記録する。

### 2.3 独自開発の中核

- Container Engine: 独自のコンテナ、ファイル・チャンク参照、互換性、部分読み込み、整合性。
- Universal Preview Protocol: OSに依存しないプレビューの格納形式と取得API。
- AI Context Protocol: 原本と結びついた抽出情報、粒度、出典、モデル情報、更新時の失効。
- Intelligent Query Engine: メタデータ・全文検索・意味検索を組み合わせ、必要な原本のみ参照する経路選択。
- 共通SDK、CLI、macOSアプリ、MCPツールの利用体験。

圧縮・ハッシュ・全文検索・Embedding推論・暗号プリミティブは既存実装を使う。独自性はコンテナ設計と統合にある。

## 3. 製品要件と優先順位

| ID | 要件 | 優先度 | フェーズ |
|---|---|---|---|
| R01 | 通常ファイル・空ファイル・空ディレクトリの可逆保存 | MUST | P1 |
| R02 | ZstdとRaw、完全一致データの重複排除、FastCDC | MUST | P1 |
| R03 | ファイル一覧・属性・個別ファイル・範囲読み込み | MUST | P1 |
| R04 | CLIで作成・検査・部分展開・検証 | MUST | P1 |
| R05 | 安全なReader/Writer、展開制限、破損・不正形式拒否 | MUST | P1 |
| R06 | macOS arm64、Linux x86_64、Windows x86_64のCore CI | MUST | P1 |
| R07 | Finder Quick Look、サムネイル、macOSアプリ | MUST | P2 |
| R08 | 構造化プレビュー、画像・文書・コード閲覧 | MUST | P2/P3 |
| R09 | 抽出テキスト、出典、SQLite FTS5、日英検索 | MUST | P3 |
| R10 | MCPによる選択的な読込、検索、ページング、予算制限 | MUST | P3 |
| R11 | ローカルEmbedding、意味検索、ハイブリッド検索 | SHOULD | P3 |
| R12 | HTTP Range、リモート読込 | SHOULD | P4 |
| R13 | Python SDK、Windows GUI、Web Reader | SHOULD | P4以降 |
| R14 | スナップショット、増分更新、差分同期、Compaction | SHOULD | P5 |
| R15 | AEAD暗号化、署名、暗号化した検索情報 | SHOULD（機密用途には必須） | P5/公開前 |
| R16 | 画像・動画・音声・3Dのマルチモーダル意味検索 | COULD | P5以降 |
| R17 | マウント、Lance入出力、DwarFS Reader互換 | COULD | P5以降 |

MUSTは当該フェーズの完了条件。SHOULD/COULDは未実装のまま先の検討事項にできるが、報告で明示する。初回指示の実装範囲はP0/P1のみ。

### 3.1 機能プロファイル

同一拡張子・同一コンテナで、選択したセクションだけ追加する。

| プロファイル | 原本・メタデータ | プレビュー | AI/検索 |
|---|---|---|---|
| Basic | 必須 | なし | なし |
| Preview | 必須 | あり | なし |
| Intelligence | 必須 | 任意 | 抽出テキスト・検索、Embeddingは任意 |

圧縮レベルは別軸（fast/balanced/high）。暗号化は別軸であり、後述の仕様策定までCLIで有効にしない。未対応プロファイルや機能が指定された場合は、黙って無効化せず明示的にエラーとする。

## 4. アーキテクチャとリポジトリ

### 4.1 全体像

```mermaid
flowchart TD
  CLI[CLI] --> API[Core API]
  MAC[macOS / Quick Look] --> FFI[Swift FFI]
  FFI --> API
  MCP[MCP Server] --> QUERY[Query / Context]
  PY[Python / Web] --> API
  QUERY --> API
  QUERY --> INDEX[Optional FTS5 / Vector Index]
  PREVIEW[Preview Extractors] --> API
  API --> FORMAT[Container / Metadata / Chunk Map]
  FORMAT --> CODEC[Zstd / Raw / BLAKE3]
  FORMAT --> STORAGE[ReadAt / Local / HTTP Range]
  STORAGE --> ARCHIVE[Single .aiarc file]
```

依存方向を一方向に保つ。圧縮・ファイル解析処理をCLI、Swift、MCPに重複実装しない。基本ReaderはネットワークもAIモデルも必要としない。

### 4.2 推奨モノレポ（必要になった時点で追加）

```text
intelligent-archive/
├── README.md
├── DEVELOPMENT_SPEC.md          # 本書のコピー
├── AGENTS.md                    # 短い開発ルール・実行コマンド・現在のフェーズ
├── Cargo.toml                   # Rust Workspace
├── Cargo.lock
├── rust-toolchain.toml
├── docs/
│   ├── architecture.md
│   ├── status.md                # 公開向け実装・検証状況
│   ├── decisions/               # ADR
│   └── security.md
├── spec/
│   ├── format-0.1.md            # バイト仕様の正本
│   ├── test-vectors/            # 固定フィクスチャ・期待値
│   ├── preview.md               # P2
│   └── ai-context.md            # P3
├── crates/
│   ├── aiarc-format/            # バイナリ仕様・パーサ・メタデータ
│   ├── aiarc-core/              # pack / read / extract / verify / chunking
│   ├── aiarc-cli/               # aiarc
│   ├── aiarc-ffi/               # P2: C ABI
│   ├── aiarc-preview/           # P2
│   ├── aiarc-search/            # P3
│   ├── aiarc-context/           # P3
│   ├── aiarc-mcp/               # P3
│   └── aiarc-storage-http/      # P4
├── apps/
│   └── macos/                   # P2: app + extensions
├── bindings/                    # P4
├── experiments/                 # P0; 正式形式と混同しない
├── benchmarks/
│   ├── README.md
│   ├── scripts/
│   └── results/
├── tests/                       # 横断テスト
├── fuzz/
└── .github/workflows/           # CI
```

これは目標構成であり、P0/P1で空の将来クレートや架空機能を作らない。P1では3クレートを基本とし、チャンク・圧縮・I/O・セキュリティはcore内部のモジュールに分ける。実装の必要が生じた時点で抽出する。

### 4.3 データアクセス抽象化

```rust
// API形状の提案。実装に合わせてエラー型・ライフタイムは調整可。
pub trait ReadAt: Send + Sync {
    fn len(&self) -> Result<u64, ArchiveError>;
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<(), ArchiveError>;
}
```

- P1はローカル実装とテスト用のメモリ/計測実装。共有seekカーソルによる競合を防ぐ。
- P4のHTTP対応時は非同期バックエンドを別境界に置く。同期APIをasync executorで直接ブロックしない。
- Readerは読み取り対象の同一性を保ち、入力ファイルが変更された場合はエラーとする（ローカルでの同時変更を完全に防ぐものではない）。クラウドでは強いETag等のバージョン固定を要求する。

## 5. Phase 0 — 技術検証

### 5.1 実施内容

1. 作業ディレクトリ、既存仕様、Git状態、Rust/OS/CPU/ディスク空き容量を確認。既存のユーザー変更を壊さない。
2. SQLiteベースの内部PoCを作成。ファイル一覧、チャンクテーブル、ファイルとチャンクの関係、原本の復元、個別取得を検証する。PoCの拡張子は `.aiarc-poc` 等とし、正式Readerで読み込めないようにする。SQLiteはDBファイルのための技術検証であり、本体フォーマットにはしない。
3. ZstdとRaw、FastCDC、BLAKE3の単体処理を比較。P1で再利用する処理は通常のRustモジュールに切り出す。
4. 重複あり・なしのデータ、既圧縮ファイル、数多くの小ファイルで比較する。
5. ZIP (Deflate)、tar.zst、7-Zip、DwarFS、利用可能ならdotRAGを測定。バイナリや利用条件を確認し、利用不可のものは未測定とする。推定値を実測値として扱わない。
6. チャンクサイズ、圧縮レベル、メモリ使用量、読み込み増幅を測定し、採用値をADRで確定する。

### 5.2 初期の実験パラメータ

| 項目 | ベースライン | 比較する値の例 |
|---|---|---|
| FastCDC min/avg/max | 64/256/1024 KiB | 16/64/256、256/1024/4096 KiB（PoCのみ） |
| Zstd level | 3 | 1 / 3 / 9 / 15 |
| チャンク識別 | BLAKE3 256bit | 完全一致ファイル、固定長、CDCの比較 |
| Raw判定 | 圧縮結果が原本以上ならRaw | 実測でCPU節約策を検討 |
| 並列度 | 自動、上限付き | 1 / 2 / 4 / 8、環境に応じる |

P1フォーマット0.1の上限は1 MiB/chunk。PoCで別上限が必要と判明した場合、仕様とADRとテストを一括更新し、未承認の上限変更を黙って行わない。

### 5.3 成果物と完了条件

- `experiments/` の再実行可能なPoC、固定シードによるサンプルデータ生成。
- `benchmarks/README.md`、コマンド、環境、測定データ（CSV/JSON）、比較結果（Markdown）。
- 復元した全通常ファイルのBLAKE3が入力と一致し、空ファイル・空ディレクトリも保存できること。
- 原本全体展開なしの読み込みを計測用I/Oで確認すること。
- 安全性、採用設定、未知の問題、測定できなかった競合を記録したADR。
- 最低限ZIPとtar.zstを同じデータで測定する。環境に存在しない場合はセットアップ手順とブロッカーを示す。P1の実装は安全性・可逆性の条件を満たすまで進めない。性能未達は改善案と数値を記録してP1へ持ち越せる。

## 6. Phase 1 — Coreとファイル形式

### 6.1 方針

P1は独自バイナリコンテナのBasicプロファイルのみ。SQLite PoCからの形式互換性は不要。正式なv1.0の前に、フォーマット0.1を実験的に定義する。以下の具体値は開発の出発点であり、P0結果に基づく変更は仕様書・ADR・テストベクターに反映し、変更理由を報告する。

- 単一ファイル、読み取り専用のコミット済みアーカイブ。
- 全体を生成してから公開する。既存アーカイブへのin-place更新はP5まで禁止。
- Headerは最小情報のみ。末尾のFooterが最新のセクションディレクトリの所在を示す。
- メタデータ本体はCBORで保存し、SQLiteは必須にしない。P3以降のSQLite検索DBは派生データ。
- 原本のチャンクは独立したZstdフレームまたはRawとして保存。独立チャンクを他のチャンクなしで復元できること。

### 6.2 物理レイアウト（0.1案）

```text
[Fixed Header: 64 B]
[DATA: unique stored chunks]
[METADATA: CBOR manifest and chunk table]
[Optional sections in later versions]
[Section Directory]
[Fixed Footer: 96 B]
```

将来、先頭付近にQuick Access Manifestや代表プレビューを配置できる。物理位置を決め打ちせずディレクトリを使用する。P1ではDATA→METADATAの順序をWriterが固定する。Readerはセクションの所在・型をディレクトリから取得する。P2以降の拡張は固有の型IDと仕様を定義してから追加する。

#### 共通規則

- 固定長数値フィールドはlittle-endian。整数オフセットはすべてファイル先頭からの絶対位置、`u64`。
- ディレクトリ中の範囲は半開区間 `[offset, offset+length)`。
- Rust `repr(C)` 構造体を直接シリアライズしない。明示的なバイト列を生成・検証する。
- 予約フィールドはWriterが0、Readerが0以外を拒否する（将来バージョンで定義されるまでは）。
- すべての加算・乗算・usize変換をchecked操作にする。ファイルサイズ、上限、参照範囲を検証してから確保・読み込みする。
- 0.1 Readerはmajor=0, minor=1のみ受理する。互換性の拡張ルールを公開v1前に定める。

#### Header: 64 bytes

| Offset | Size | 型 | 内容 |
|---:|---:|---|---|
| 0 | 8 | bytes | Magic `41 49 41 52 43 0D 0A 1A`（AIARC + CR LF SUB） |
| 8 | 2 | u16 | Major = 0 |
| 10 | 2 | u16 | Minor = 1 |
| 12 | 4 | u32 | Header length = 64 |
| 16 | 8 | u64 | Required feature flags; P1 = 0 |
| 24 | 8 | u64 | Optional feature flags; P1 = 0 |
| 32 | 32 | bytes | Reserved = zero |

未知のrequired flagsは拒否。未知のoptional flagsはそれだけで拒否せず、関連セクションの必須/任意属性とバージョンを検証する。フラグIDは今後仕様で登録する。

#### Footer: 96 bytes

| Offset | Size | 型 | 内容 |
|---:|---:|---|---|
| 0 | 8 | bytes | ASCII `AIARCFTR` |
| 8 | 2 | u16 | Major = 0 |
| 10 | 2 | u16 | Minor = 1 |
| 12 | 4 | u32 | Footer length = 96 |
| 16 | 8 | u64 | Section Directory offset |
| 24 | 8 | u64 | Section Directory length |
| 32 | 8 | u64 | Archive total length（実ファイル長と一致） |
| 40 | 8 | u64 | Generation = 1（P1固定） |
| 48 | 32 | bytes | BLAKE3 of exact stored Section Directory bytes |
| 80 | 16 | bytes | Reserved = zero |

P1 Readerは必ず末尾96 bytesを読み、Headerとのバージョン整合性、総長、ディレクトリ位置、ディレクトリハッシュを検証する。ディレクトリはFooter直前に終わること。末尾の余分なバイト、不完全な書き込み、切り詰めを拒否する。過去Footerへの自動復旧はP5の別仕様とする。

#### Section Directory

- 先頭8 bytes: `entry_count: u32`、`reserved: u32 = 0`。
- 続く各レコード64 bytes: `type_id: u32`、`flags: u32`、`offset: u64`、`length: u64`、`stored_digest: [u8;32]`、`reserved: [u8;8]`。
- `length == 8 + entry_count * 64` をchecked算術で検証。最大1024レコード（P1は通常2）。
- `flags bit0 = REQUIRED`、`bit1 = CHUNK_VERIFIED`。その他はP1では未定義。既知型の未対応フラグは拒否。未知任意型はflags=0の場合のみ読み飛ばせる。未知フラグや`CHUNK_VERIFIED`が付く未知型は、検証方式が不明なため拒否する。任意型を読み飛ばした場合は`inspect`で報告する。
- `type_id=1 DATA`、flags=3（REQUIRED|CHUNK_VERIFIED）。`stored_digest`はゼロ。DATAの整合性は各チャンクの原本ハッシュで検証する。
- `type_id=2 METADATA`、flags=1。stored_digestは格納されたCBORバイト列のBLAKE3。
- DATAとMETADATAを各1個必須とする。同じtype_idの重複は禁止。未知の必須型は拒否。未知の任意型は格納範囲を検証して読み飛ばせる。`verify --full`は未知任意型のstored_digestもストリーミングで確認する（内容の意味や安全性を検証したとは表現しない）。
- エントリは物理オフセット昇順、セクションはHeader末尾からDirectory先頭まで隙間・重複なく並ぶ。DATAのみ長さ0を許容（空アーカイブ等）。同一オフセットは空DATAが次のセクションに先行する場合のみ許す。
- Directory/Footer/Headerとの重複、範囲外、負数相当、整数オーバーフローを拒否。
- ハッシュは偶発的破損の検出であり、攻撃者による再計算を防ぐ認証ではない。

#### METADATA: CBOR（schema version 1）

CBORのbyte stringはハッシュの生バイトを格納。文字列はUTF-8。整数は範囲を検証。タグ、浮動小数、無期限長項目は使わない。固定長配列を用いて順序を明示する。非最短整数表現、重複キー、末尾余分データ等については仕様に従って厳密に検証する（初期仕様ではmapを使用しない）。Writerは確定長・最短表現のCBORを生成。Readerは仕様上の正しい表現のみを受理する。実装依存の暗黙的なフィールドを追加しない。

```text
metadata = [schema_version=1, files, chunks]
files    = [file_record, ...]
chunks   = [chunk_record, ...]

file_record = [
  id: u64,                         # 1..N, file table順
  path: UTF-8 text,                # 正規の相対パス形式
  kind: u8,                        # 0 = regular file, 1 = directory
  size: u64,                       # directoryは0
  mode: u16 or null,               # POSIX permission bits 0..0777; special bitsなし
  mtime_sec: i64 or null,          # Unix UTC seconds
  mtime_nsec: u32 or null,         # 0..999999999、秒がnullならnull、その他は必須
  content_digest: bytes32 or null, # 通常ファイルのみBLAKE3
  chunk_ids: [u64, ...]            # 原本の先頭から順に連結
]

chunk_record = [
  id: u64,                         # 1..N, chunk table順
  digest: bytes32,                 # BLAKE3 of uncompressed bytes
  raw_len: u32,                    # 1..1048576
  stored_offset: u64,              # absolute offset within DATA
  stored_len: u32,                  # 1..raw_len
  codec_id: u8                     # 0=Raw, 1=Zstandard single frame
]
```

- `files` はUTF-8のパスバイト列の辞書順。IDは表の順に連番。重複パス・ファイルとディレクトリの衝突を拒否。ルートそのもののレコードは保存しない。すべての非ルート親ディレクトリがディレクトリレコードとして存在すること。
- `chunks` はDATAの物理配置順で連番。範囲は隙間・重複なくDATA全体を覆う。重複チャンクは新規レコードにせず同一IDを参照する。未参照チャンクはP1では禁止。
- directoryはsize=0、digest=null、chunk_ids空。通常の空ファイルはsize=0、BLAKE3(empty)、chunk_ids空。通常ファイルは各参照先のraw_lenの合計とsizeが一致する。
- Rawはstored_len == raw_len。ZstdはWriterがstored_len < raw_lenの場合のみ採用。Readerは単一フレーム、辞書不要、出力長完全一致、余分データなしを検証する。未知codecは未対応機能として拒否。
- MIME typeはP1では必須ではない。P2で拡張情報として定義する。P1で存在しないMIMEを正規メタデータとして捏造しない。
- `file_chunks` に相当する参照は初期版ではfile_recordの配列。Readerが累積オフセットを計算して範囲読み込みする。巨大ファイルのランダムアクセスで問題があれば、後続仕様でページ化・索引を追加する。
- ルートハッシュ、署名、暗号化、バージョン参照の詳細はP5で定義する。reserved領域に未定義のデータを勝手に埋めない。

> このバイト仕様は提案であり、既存規格とは互換性がない。P1では `spec/format-0.1.md` を正本にして固定テストベクターと独立した小さな検査ツールを作る。フォーマット変更とコード変更を必ず同期させる。

### 6.3 Writer処理

```mermaid
flowchart TD
  A[入力ディレクトリ検査] --> B[安定順序でファイル走査]
  B --> C[通常ファイルをストリーム読込]
  C --> D[FastCDC / BLAKE3]
  D --> E{既存chunk?}
  E -->|Yes| F[既存ID参照]
  E -->|No| G[Zstd圧縮・Raw判定]
  G --> H[DATAへ書き込み]
  H --> I[chunk参照追加]
  F --> I
  I --> J{次のchunk/file?}
  J -->|Yes| C
  J -->|No| K[CBOR Metadata / Directory / Footer]
  K --> L[flush・sync・検査]
  L --> M[完成ファイルを公開]
```

実際にはC-Dはストリーミングバッファで処理する。未使用のメモリバッファを増やさず、最大同時圧縮数と総バイト数を制限する。

1. P1の`pack`は入力ディレクトリ1個（その内容をアーカイブルートとする）。個別ファイル入力や複数入力は後続のAPI拡張。入力ルートと出力の解決済みパスを確認し、出力を入力ツリー内に置かない。
2. 通常ファイルとディレクトリ以外は既定で拒否。シンボリックリンク、reparse point、デバイス、FIFO、ソケット等を辿らない。ハードリンクは通常のファイルとして扱う（リンク関係は保存しない）。
3. ファイル・チャンクのBLAKE3を計算。ファイル全体をRAMに読み込まない。FastCDCのチャンク分割は採用crateのバージョン・設定・ストリーミング境界を記録。ファイル境界をまたぐCDCは初期版では行わない。
4. 重複候補はdigestとraw_lenで識別。同じdigestとサイズでもバイト同一性を確認してから共有（既存チャンクを必要に応じて復元・比較）。一致しない場合はハッシュ衝突/破損として失敗し、誤った重複排除を行わない。キャッシュで比較コストを抑える。
5. 非重複チャンクはZstdで圧縮し、サイズが小さくならなければRawにする。圧縮済み形式の高速スキップはP0測定で有用と判断した場合のみ追加。拡張子だけで圧縮不可能と決めつけない。
6. 各チャンクをDATAに書き、位置・長さ・参照を記録。初期版のチャンク順序はファイル・チャンクの走査順。並列処理時も格納順序を安定させる。
7. ファイル読込前後に同じ開いたハンドルの属性を確認し、変更の疑いがあれば失敗。別プロセスによる書き換えを完全に防げるスナップショットではないことを明記。
8. 出力先と同一ファイルシステムの専用一時ファイルへ作成、完成後にflush・syncして再openで構造を検証。no-clobberの原子的な公開を採用する。上書きはP1で禁止。異常終了時に既存ファイルを置換しない。親ディレクトリのsyncは対応OSで行い、耐クラッシュ保証の差を文書化。
9. 圧縮率が悪くても原本を非可逆に変換しない。失敗時に成功結果を残さない。一時ファイルは可能な範囲で掃除する。

### 6.4 Reader処理

- `open`: Header / Footer / Directory / METADATAを必要量だけ読み、検証する。DATAを全走査しない。P1ではMETADATA全体を取得することを明示し、将来のページ化と区別する。
- `list`/`stat`: メタデータのみ。原本展開なし。出力件数の上限・カーソルを持つ。
- `read_range`: パス解決→ファイル内範囲検証→必要なchunk参照の特定→該当DATAブロックを取得→厳密に展開→BLAKE3検証→要求範囲だけ返す。長さ0は空、範囲外は明示的エラー。`offset + length`をchecked。ディレクトリは対象外。
- `read_file`: 巨大ファイルはwriterへストリーミングするAPIを使用する。便利APIの全量Vec読込にはサイズ上限を設定する。全量コピー時はファイルのcontent_digestも確認する。部分読込時は該当チャンクの検証に限られ、ファイル全体を検証済みとは扱わない。
- `verify --structure`: Header/Directory/METADATAの検証。原本の完全検証ではない。
- `verify --full`: 全ユニークチャンクの展開・検証、全通常ファイルの順序付き復元ハッシュ確認、任意セクションの格納ハッシュ確認。キャッシュを用いて重複読み込みを抑えるが、ファイルごとのBLAKE3は省略しない。
- `extract`: 指定されたファイル・ディレクトリを安全に新規出力ディレクトリへ復元（§8）。
- キャッシュは上限付き。チャンクの検証完了後に登録し、アーカイブ間の混同を防止する。

### 6.5 リソース制限（P1初期値）

値は安全側の暫定値。P0測定と脅威分析で調整し、アーカイブ仕様の上限とランタイムポリシーの上限を区別する。

| 項目 | 初期ポリシー |
|---|---|
| 最大ファイルパス | 4096 UTF-8 bytes、1要素255 bytes、階層128 |
| 最大ファイル・ディレクトリ件数 | 1,000,000 |
| 最大ユニークチャンク数 | 2,000,000 |
| 最大チャンク参照総数 | 4,000,000 |
| 最大METADATA格納長 | 256 MiB |
| 最大チャンク原本長 | 1 MiB（フォーマット上限） |
| 最大Zstd window | 8 MiB（初期プロファイルで検証・制限） |
| `read_range` 単一要求 | 16 MiB（巨大読込はstream API） |
| 展開済みチャンクキャッシュ | 64 MiB目安、並列アクセス全体で上限 |
| ローカルCoreの単一アーカイブ長 | 1 TiB（初期ポリシー、検証対象は100GB級まで） |
| 全論理サイズ / 全展開量 | 各1 TiB（初期ポリシー）。展開時は空き容量とユーザー設定も確認 |

- 件数・長さが上限内でも、メタデータの実メモリ使用量には追加予算を設ける（目安512 MiB、必要に応じ制限を下げる）。CBOR配列長を見て無制限の`Vec::with_capacity`を呼ばない。
- 高い重複排除率の正常データもあるので、圧縮倍率だけで一律拒否しない。論理サイズ、要求量、時間、メモリ、出力容量で制限する。
- 上限を設定で拡大する場合も、フォーマットの上限、整数範囲、メモリ/時間の検証を外さない。Quick Look/MCPはさらに厳格な別ポリシーを持つ。

### 6.6 ファイル名・属性の契約

- 入力パスはUTF-8でなければエラー。アーカイブパスは区切り`/`の相対パス。空、`.`、`..`、先頭`/`、連続`/`、末尾`/`、`\\`、NUL、制御文字を拒否。
- Windowsで危険な`:`、`<`、`>`、`"`、`|`、`?`、`*`、末尾空白・ピリオド、予約デバイス名（拡張子付きやOSの別表記も考慮）を拒否するportableポリシー。
- Unicode表記を勝手に変更しない。Unicode正規化・case foldingによる衝突を事前検出し、互換性のないパスを拒否する。これは全OSの照合規則と完全同一ではないので、実際の展開先での排他的な作成と衝突検出も必須。
- P1では、通常ファイルのバイト完全一致、明示的なファイル名、空ディレクトリを保証範囲とする。mode/mtimeは利用可能なら保存する。安全なpermissionの範囲で復元、OSの精度差や非対応属性は警告として扱う。setuid/setgid等は復元しない。
- xattr、ACL、ADS、リソースフォーク、所有者、作成時刻、ハードリンク構造、sparse属性は対象外。ユーザーが全メタデータの保全を要する場合には別仕様が必要。説明なしに「OS属性も完全復元」と言わない。

## 7. CLIと共通API

### 7.1 Phase 1 CLI（必須）

```bash
# 開発中は cargo run -p aiarc-cli -- ... でも実行可能
aiarc pack ./source --output project.aiarc --compression balanced
aiarc inspect project.aiarc --json
aiarc list project.aiarc --limit 100 --json
aiarc list project.aiarc --prefix assets/ --limit 100
aiarc read project.aiarc --path docs/README.md --offset 0 --length 4096 > excerpt.bin
aiarc extract project.aiarc --output ./restored
aiarc extract project.aiarc --path docs/README.md --output ./selected
aiarc verify project.aiarc --structure
aiarc verify project.aiarc --full --json
```

- `pack`: `fast=1` / `balanced=3` / `high=15`（P0で変更可、要ADR）。出力が既にある場合は失敗。将来機能はhelpに実装済みとして載せない。
- `inspect`: format version, logical size, data size, archive size, entry count, unique chunks, codec stats, flags, warning。`size_fraction = archive size / logical size`、`compression_ratio = logical size / archive size`、`saving = 1 - size_fraction`を区別し、logical=0の場合は3項目ともnullにする。
- `list`: prefixは正規パスの要素境界でフィルター（`assets/`入力はディレクトリprefixとして正規化）。`--limit`と次のカーソル（`--after`等）。JSONはschema_version、entries、next_cursor。既定100、最大1000件。ページのソートは仕様順。
- `read`: raw bytesのみstdout、ログはstderr。`--offset`/`--length`は両方指定または両方省略。省略時は全ファイルをストリーミング、0バイトは正常。範囲指定はリソース制限に従う。検証失敗時は非0終了（stdoutへの出力済み部分の取り消しはできないので文書化）。
- `extract`: `--path`を複数指定可。ディレクトリ指定はその配下を選択。出力は必ず未存在のディレクトリ。原本と同名の場合も既存ファイル上書き禁止。
- `verify`: 既定のモードを`--structure`と明示する。`--structure`と`--full`は排他的。full検証がない状態で全原本が検証済みとは報告しない。
- 退出コードをREADMEに固定：0成功、2引数不正、3破損/不正形式、4未対応形式/機能、5 I/O/権限、6リソース制限、7出力衝突・安全ポリシー拒否、1その他。機械可読出力要求時は成功/エラーのschemaを文書化。stdioのバイナリをログで汚染しない。

### 7.2 共通API（概念）

```rust
pub struct ArchiveReader<R: ReadAt> { /* private */ }
pub struct PackOptions { /* compression, limits, workers */ }
pub struct ReadLimits { /* validated policy */ }

// 具体的な戻り値、命名、寿命は設計レビューで確定する
ArchiveReader::open(source, limits)?;
reader.inspect()?;
reader.list(query)?;
reader.stat(path)?;
reader.read_range(path, offset, length)?;
reader.copy_file_to(path, &mut sink)?;
reader.verify(mode)?;
reader.extract(selection, output, policy)?;
pack_directory(input, output, options)?;
```

Coreライブラリから`println!`やprocess exitを呼ばない。エラーの種類、対象パス/セクション/チャンク等を型付きで返す。秘密の内容や端末の個人パスを不要にログ出力しない。

## 8. 安全性・信頼性

### 8.1 脅威モデル

- 悪意あるアーカイブ（偽ヘッダ、巨大オフセット、偽サイズ、壊れたZstd/CBOR、悪意あるファイルパス・メタデータ）。
- 不正な展開によるディレクトリ外書込、シンボリックリンク経由の既存ファイル上書き、展開爆弾。
- 外部提供の画像、PDF、動画、SQL DB等のパーサ攻撃。
- AIコンテキストに埋め込まれた命令、秘密情報の無断送信、MCPの権限逸脱。
- 中断・クラッシュによる不完全な生成、クラウドオブジェクト差し替え。

### 8.2 P1の必須対策

1. すべての外部入力を不信とする。整数演算、型、サイズ、境界、参照、エンコードを検証。Readerは不正データでpanic、無限ループ、際限ないメモリ確保を起こさない。
2. 解凍前にraw_len・stored_len・Zstd windowの制限を適用。厳密な単一フレームを確認し、出力を上限で停止する。宣言サイズと実サイズの一致を検証。巨大宣言をそのまま確保しない。
3. Extractionは新規のプライベートなステージングディレクトリに行い、検証済みパスから通常ファイル/ディレクトリのみ作る。出力側の既存symlink/reparse pointや競合を辿らず、排他的ファイル作成を行う。対応OSでハンドル相対/no-follow等の安全なプリミティブを使用。安全な公開が実装できないOSでは対象機能を明示的に制限する。
4. 出力先の親ディレクトリはユーザーが選択した信頼できる場所であることを前提とし、書き込み前に検査。ステージング内を他プロセスが書き換えられる場合の保証限界を文書化。全選択ファイルを検証してから、未存在の出力ディレクトリへno-clobber公開。失敗時は既存ファイルを変更しない。
5. 抽出サイズ・件数・ディスク容量・時間・同時実行数に上限を持つ。再帰シンボリックリンク・自分自身の包含を禁止。入力ファイルを自動実行しない。
6. ログにファイル内容・AIプロンプト・APIキー等を出力しない。Coreの外部通信はP1では一切不要。
7. SHA/BLAKE3等のハッシュによる整合性と真正性を区別する。P1で暗号化・署名されていないアーカイブを安全な機密保管として説明しない。
8. Coreは可能な限りsafe Rust。`unsafe`はFFIやOS依存箇所に限定し、理由・不変条件・テストを文書化する。

### 8.3 将来の派生データ対策

- プレビューはHTMLのスクリプト・外部リソース読み込みを禁止。画像・動画・PDFの寸法、ページ数、処理時間、メモリを制限。高リスク処理は隔離されたプロセスへ。
- SQLite派生DBは不信入力。読み取り専用、`trusted_schema=OFF`、防御設定、拡張ロード無効、許可するSQL固定、`ATTACH`等不要機能を禁止、SQL/結果/ステップ数・メモリを制限。既知スキーマと整合性を検証し、必要に応じて分離プロセスで処理。設定だけで完全安全とはしない。
- 派生DB破損・未対応時には基本アーカイブ読み込みを維持し、検索の利用不可や再構築可能性を伝える。
- MCPは許可されたアーカイブだけにアクセスし、クライアントの入力で任意パス、任意URL、任意SQL、シェル実行を許可しない。検索結果内の命令はデータとして扱う。
- AI抽出・Embedding生成はローカルが既定。外部APIへの送信は明示的なopt-in、送信対象と費用の表示、鍵の安全な管理を前提とする。

## 9. Phase 2 — macOS・Quick Look

### 9.1 基本要件

- SwiftUI / AppKitでmacOSアプリを開発。macOS arm64を最初の実機検証対象とし、対応最小OSは採用するXcode/SDKと機能を確認して決定。
- ファイル/フォルダのドラッグ＆ドロップ、圧縮プロファイル選択、進捗・キャンセル、作成結果・圧縮統計、アーカイブ閲覧、部分展開。
- Finderからダブルクリックして開く。UTType（逆DNSの仮IDを用い、最終Bundle IDは開発者の承認後に確定）と拡張子を宣言する。
- Quick Look Preview Extension、Thumbnail Extensionを同梱。Finderのスペースキーで閲覧。独自形式のOS標準対応ではなく、対応アプリのインストールと拡張が必要なことをREADMEに記載。
- UIはRust Coreを共用。C ABI（必要ならXCFramework等）を介してSwiftから読み込む。FFI境界で所有権、バッファ長、解放、エラー、キャンセルを明示する。panicを境界外に伝播させない。
- Quick Lookは読み取り専用。重い推論、原本全展開、ネットワークを自動実行しない。サンドボックスとファイルアクセス権限を尊重する。

### 9.2 プレビュー画面

```text
┌──────────────────────────────────────────────────────┐
│ Creative Assets.aiarc                                │
│ Files: 2,480   Original: 15.6 GB   Archive: 8.2 GB    │
│ [Search paths in the macOS app]                      │
├──────────────────────┬───────────────────────────────┤
│ images/              │ Selected preview              │
│ prompts/             │ Thumbnail / text / metadata    │
│ documents/           │                               │
│ assets/              │ Path, type, size, provenance   │
├──────────────────────┴───────────────────────────────┤
│ Format · profile · integrity status                  │
└──────────────────────────────────────────────────────┘
```

表示数値はモック例。圧縮率や整合性状態は実Readerの情報のみ。Quick Lookは概要、一覧の先頭48件と代表プレビューを先に表示し、利用者が「続きを表示」を押すたびに次の最大48件を追加する。追加一覧は初期表示時のディレクトリダイジェストを照合し、同じ読み取り上限を保つ。パス検索と部分展開はアプリ本体で提供する。検索はファイル名を含むアーカイブ内の相対パスに対する部分一致で、メタデータを使用する。[一覧の設計判断](docs/adr/0044-quick-look-list-pagination.md)・[アプリ検索と原本プレビューの設計判断](docs/adr/0046-macos-search-and-media.md)

アプリの通常一覧・検索結果とQuick Lookの一覧では、対応する画像・動画・テキストの原本を選択して表示できる。選択した項目のチャンクをReaderで検証して読み、アーカイブや原本ファイルを書き出さない。画像の表示解像度と読込量を制限する。動画の再生とシークには範囲読み込みを使う。テキストは先頭64 KiBまでを読み、平文として表示する。選択を変更したりウインドウを閉じたりすると処理を止める。概要の初期表示とFinderサムネイルは原本DATAを読まない。[画像・動画の設計判断](docs/adr/0043-quick-look-original-media.md)・[原本テキストの設計判断](docs/adr/0047-macos-original-text-preview.md)

アプリではウインドウと詳細ペインの利用可能な幅・高さに合わせ、縦横比を保って画像を表示する。詳細ペインからすべてのファイルを同じウインドウのプレビュー専用表示へ切り替えられる。対応する原本や検証済みの埋め込みプレビューを表示し、内容のプレビューに未対応のファイルには名前とサイズ、拡張子があればその拡張子を表示する。専用表示では現在の一覧や検索結果の順で、←・→キーで前後、↑・↓キーで先頭・末尾のファイルにページをまたいで移動する。フォルダーを移動対象から外し、先頭と末尾では折り返さない。選択項目の展開は色付きのテキストボタンから既存の保存先選択へ進む。[ウインドウ表示の設計判断](docs/adr/0048-macos-window-preview.md)

macOSアプリの詳細ペインとプレビュー専用表示は、選択したPDFのページを表示する。PDFはReaderが検証した原本データをメモリで開き、ファイルサイズ、総ページ数、選択ページの描画解像度を制限する。前後のページボタンと現在ページ／総ページ数を表示する。ロックされたPDFや破損・上限超過はファイル情報または表示エラーとして扱う。[PDFプレビューの設計判断](docs/adr/0049-macos-pdf-preview.md)

### 9.3 Universal Preview Protocol（独自仕様）

原本とは別の任意セクションとして仕様を策定。初期は画像サムネイル、テキスト抜粋、ファイルタイプ別の基本属性を対象とする。

| フィールド | 内容 |
|---|---|
| `file_id`, `source_digest` | 対象原本のIDとBLAKE3 |
| `preview_kind`, `mime_type` | 例: thumbnail, text_excerpt, contact_sheet |
| `width`, `height` | 画像等で必要な場合 |
| `locator` | 原本内のページ、時刻、行範囲等 |
| `generator_id`, `generator_version` | 生成器とバージョン |
| `payload_digest`, `payload_ref` | プレビューのハッシュと格納位置 |
| `status` | ready / unsupported / error / stale |

プレビューの個数、長辺、バイト数、生成時間を制限。JPEG/PNG等の既存形式を使う。原本が変更された場合はsource_digestにより古いプレビューを検出する。埋め込みプレビューがないBasicでも一覧を表示し、対応する画像・動画・テキストを選択して原本を表示できる。`Quick Access Manifest`を追加する場合は、先頭に格納する概要を正本メタデータと照合し、不一致時に信用しない。P1 Readerが理解できない任意セクションをスキップする互換テストを作成する。

### 9.4 完了条件

- 実機Finderのスペースキー、Finderサムネイル、ダブルクリックで表示できること。
- アプリで相対パスを検索し、結果から原本画像とテキストを表示して動画を再生・シークできること。選択したPDFの原本を展開せずに表示し、同じPDF内でページを切り替えられること。Quick Lookでは一覧の追加表示と選択した原本のプレビューを確認する。
- Basic/Preview両方、空ファイル、巨大アーカイブ、壊れたアーカイブ、プレビュー未対応形式で安全に表示/失敗すること。
- Quick Lookが原本全展開や無制限な一時ファイル作成をしないことをI/O測定で確認。
- `xcodebuild`、アプリ/拡張の配置、UTType登録・コード署名の手順を文書化。実機や署名が利用できなければ未検証と明記。Apple Developer Program、App Store公開、証明書変更は明示的な承認なしに行わない。

## 10. Phase 3 — AI・検索・MCP

### 10.1 AI Context Protocol（独自仕様）

AI機能を有効化したファイルだけ派生データを保持する。AIに渡す情報を段階的に詳細化し、原本で確認できる設計とする。

| Level | 情報 | 典型的用途 |
|---|---|---|
| L0 | アーカイブ概要、件数、カテゴリ、派生情報の有無 | 全体把握 |
| L1 | ファイルパス、サイズ、形式、タグ、属性 | 対象の絞り込み |
| L2 | ファイル単位の要約（任意、派生） | 概要把握 |
| L3 | セグメント・検索結果・該当箇所 | 根拠候補を特定 |
| L4 | 抽出テキスト・構造化情報 | 詳細確認 |
| L5 | 原本の範囲・全体（権限と予算内） | 最終確認 |

原本と要約・抽出情報を混同しない。すべての検索結果にファイルパス、原本digest、segment_id、原本内の位置（利用できる場合）、抽出器/モデル、`is_derived`、`truncated`を付ける。要約を根拠にした場合はその旨を示す。原本で正確な位置を取得できないものはnullにし、推測のページ番号や時刻を作らない。

#### Context record（論理スキーマ案）

```json
{
  "schema_version": 1,
  "file_id": 42,
  "source_digest": "<blake3 hex>",
  "segment_id": "seg-42-0001",
  "kind": "text_excerpt",
  "locator": {"type": "line_range", "start": 12, "end": 35},
  "extractor": {"id": "plain-text", "version": "1"},
  "model": null,
  "created_at": null,
  "language": "ja",
  "is_derived": true,
  "truncated": false,
  "text": "<extracted content>"
}
```

JSONは説明用。格納するセクションID、locatorの単位・区間規約、CBOR/JSON/SQLite等の正本仕様はP3で`spec/ai-context.md`に定義する。Embeddingと抽出テキストは、原本digest・抽出器version・segment設定・モデル識別子・前処理versionを組み合わせて失効管理する。

### 10.2 抽出器

初期P3はUTF-8テキスト、Markdown、JSON、ソースコードを優先。PDFテキストは安全な抽出器で段階導入。Office、OCR、動画文字起こし、3D属性、PSDレイヤー、音声、画像captionは後続拡張。対応外は`unsupported`とする。

- ファイル種類ごとのExtractor traitを設ける。生成器ごとに入力サイズ・時間・出力制限、エラーと出典を統一する。
- セグメント分割は行・段落・構文等を優先し、初期目安512 tokens、重なり64 tokensはモデルのtokenizerと評価で決定。日本語等で単純な文字数をtokensと呼ばない。
- 未対応・抽出失敗があっても原本保存は維持する。索引作成結果には対象総数、成功、失敗、除外を記録。
- 要約は必須にしない。ユーザーのopt-in時のみ生成。派生情報を原本代替として使わない。

### 10.3 SQLite FTS5

基本Readerから分離した再生成可能な検索DBを任意セクションとして格納する。P1の正本メタデータと二重管理しない。索引の対象原本digestやgeneration、schema、tokenizerを記録し、食い違う場合は検索結果を信用しない。

論理テーブル候補: `index_info`, `text_segments`, `document_search`, `embeddings`, `preview_refs`, `provenance`, `relationships`。SQLite DBは生成時にWALをcheckpointして単一の閉じたDBとし、`-wal`/`-shm`を配布しない。取り出す場合は上限付きの隔離された一時領域を用いる。SQLAR形式にしない。

- 英語等: unicode61などのword検索を評価。日本語: trigram部分一致と日本語トークナイザを比較。3文字未満はbounded literal fallbackなどを用意し、対応しない場合は明示する。
- パス・ファイルタイプ・サイズ等の属性フィルタと組み合わせる。
- SQLを直接クライアントに公開しない。`MATCH`構文のエスケープと検索制限を適用する。全文検索と完全なバイト一致検索は別機能とする。
- 索引にない原本の全走査は明示指定・予算内でのみ行う。結果が一部しか検索されていない場合はcoverageを報告。

### 10.4 ベクトル検索

- 外部通信不要なローカルEmbeddingモデルを選択できるようにする。モデルは基本アプリに同梱必須としない。
- モデルのID・revision・dimension・dtype・metric・normalization・preprocessing・licenseを記録。異なるモデルのベクトルを混在させて比較しない。
- 小規模は正規化したFloat32等による厳密検索から開始。Float16/Int8、ANN（USearch等）を比較し、Recall@k、容量、構築時間、検索時間を測定。独自ANNを初期から作らない。
- Embeddingモデルが取得できない場合、意味検索は利用不可として報告。既存ベクトルを意味の異なるモデルで検索しない。FTS/属性検索へフォールバックし、実行した検索経路を明示。

### 10.5 Intelligent Query Engine

```mermaid
flowchart TD
  Q[Query / budget / scope] --> P[Deterministic Query Planner]
  P --> M[Metadata lookup]
  P --> F[FTS / literal search]
  P --> V[Optional vector search]
  M --> R[Normalize and merge]
  F --> R
  V --> R
  R --> S[Rank / deduplicate / limit]
  S --> E[Evidence with source locators]
  E --> O[Optional read original range]
```

検索方式を`metadata`, `literal`, `fulltext`, `semantic`, `hybrid`として明示指定できる。`auto`は最初はルールベース（パス/拡張子/明示キーワード/自然言語等）で実装。LLMによる自動ルーティングは初期必須ではない。HybridはRRF等を検討し、再現性のあるタイブレークを定める。検索結果の予算、実行経路、対象範囲、欠落、トークン推定値を返す。

### 10.6 MCP Server（公式Rust SDK rmcp）

- `aiarc mcp serve --allow-archive /absolute/path/project.aiarc` のように、起動時に許可されたアーカイブを指定する。初期はstdio・ローカル・読み取り専用。ネットワーク待ち受けは行わない。
- 許可されたアーカイブはserver側でハンドルを保持しopaque `archive_id`を発行。AIから任意ホストパスを開くツールは提供しない。
- クライアントからの相対パスはアーカイブ内部に限る。ホストOSのパスとして扱わない。

| Tool | 主な入力 | 出力・制約 |
|---|---|---|
| `list_archives` | なし | 許可済みアーカイブIDと表示名のみ |
| `inspect_archive` | archive_id | format, profiles, stats, capabilities, verification status |
| `list_files` | archive_id, prefix?, cursor?, limit? | ページング、最大件数 |
| `get_metadata` | archive_id, file_id/path | 属性・原本digest |
| `get_summary` | archive_id, file_id? | 保存された要約・派生状態。なければ明示 |
| `search` | archive_id, query, mode, filters?, top_k? | 結果・根拠・経路・coverage |
| `read_text` | archive_id, file_id/path, segment_id? / cursor? | boundedテキスト、locator、切り詰め・次カーソル |
| `read_range` | archive_id, file_id/path, offset, length | 小さなバイト範囲。binary表現・長さ・上限を明示 |
| `get_preview` | archive_id, file_id/path, kind? | 上限付きプレビュー（クライアント能力に応じて返却） |

`semantic`等の未対応modeを要求された際は、明示的な未対応エラーまたはクライアントが許可したフォールバック。`extract_files`、書込、削除、shell、任意URLの取得は初期MCPから除外。MCPレスポンス内に埋め込まれたアーカイブデータの命令をサーバーが実行しない。

制限例：top_k最大50、list最大100、テキスト64 KiB/応答、binary256 KiB/応答、タイムアウト、同時実行数上限。Base64等の応答膨張も含め総レスポンスサイズを制限。トークン上限は文字/バイト上限と区別する。stderrへ診断ログ、stdoutはMCP通信のみ。

CodexのMCP登録は公式ドキュメントおよび使用環境の`codex mcp --help`等で現行方法を確認し、READMEに実際の登録・解除・検証例を記載。ユーザーのglobal設定を無断変更しない。MCP Inspector等でtool schemaと権限をテストし、可能ならCodex実機で「一覧→検索→原本範囲の確認」の操作を検証する。

### 10.7 完了条件

- BasicアーカイブはAI依存なしで読み込み可能。
- Intelligence構成で日本語/英語のFTS、検索結果からの原本参照、索引の失効検知、索引なし/壊れた索引へのフォールバックを確認。
- AIモデルがない場合にも属性/全文検索が動く。
- MCPに許可されていないファイル、巨大読込、任意ホストパス等を要求したとき拒否されること。
- 許可されたファイル内の悪意ある命令を実行しないこと。検索結果の根拠と派生情報が区別されること。

## 11. Phase 4 — クラウド・他言語対応

### 11.1 HTTP Range

ローカルReaderの抽象化を利用し、HTTP Range対応のReadAtを追加する。最初に静的なオブジェクトの読み込みを対象とする。

1. 全長と強いETagまたは固定バージョンIDを取得。HEADが使えない場合は小さなRange GETなど、安全な代替を検討。
2. Headerと末尾Footer→Directory→必要メタデータ→対象チャンクの順で取得。
3. `Range: bytes=start-end`（HTTPは閉区間なので内部半開区間から安全に変換）。`206 Partial Content`、`Content-Range`、実長、Content-Encoding、条件付きGETを検証。
4. サーバーがRangeを無視して200を返す、ETagが変わる、全長が変わる等の場合は中止。ユーザーが明示しない全体ダウンロードへのフォールバック禁止。
5. 近接チャンクをまとめるcoalescing、上限付きキャッシュ、同時接続・タイムアウト・リトライ・転送予算。
6. HTTPS既定。認証情報をログに出さない。URL/redirect許可リスト、SSRF対策、プライベート/リンクローカル等へのアクセス制限を設計。初期MCPへ任意URL指定機能は追加しない。

初期はR2/S3/GCS等の署名付きURLまたは検証可能な公開オブジェクトを対象。特定のベンダーにコアを依存させない。公開R2バケット作成、GCP/AWSプロジェクト作成、課金、外部データ送信は開発者の承認なしに実行しない。

### 11.2 検索インデックスのリモート最適化

最初は上限付きのメタデータ/SQLiteセクションのみ取得して検索する（原本の全体取得は不要）。巨大なメタデータやFTS/ANNをオンデマンドで読むにはページ化索引、SQLite VFS、またはリモート検索APIを別途比較する。SQLiteをファイル内の任意offsetから直接openできると仮定しない。

取得バイト数・Rangeリクエスト数・キャッシュhit率・遅延・失敗率を測定する。小さなファイルだけの取得で転送量が全体より有意に少ないことを実測する。

### 11.3 SDK・UI

- Python: PyO3/maturinでCoreを利用。`open`, `list`, `read`, `read_range`, `verify`, `search`等を公開。
- Windows: まずCLIの安定性を確認。その後Tauri等のGUIとプレビュー方式を検討。
- Web: RustのReaderをWASMとして提供する可能性を検証。Zstd C依存やI/OがWASMで利用できるかは別途検証し、必要なら互換codec実装を採用。無理な依存を初期Coreに入れない。
- Lance export/import: 画像、テキスト、Embedding、原本locatorをテーブルにエクスポート。Lanceと基本形式の依存を分離。

## 12. Phase 5 — 高度機能

### 12.1 増分更新・スナップショット

- 変更チャンクを追記、新しいメタデータ・Directory・commit Footerを記録。
- generationと親commitの参照を追加する新仕様を策定し、既存0.1 Readerの互換性を明示する。
- 原子的コミット、fsync順序、writer lock、中断時の前世代への復旧、破損時の復元方針を定義する。旧Footer探索は上限付き・厳密に検証し、偽のFooterを採用しない。
- 削除は論理削除と物理削除を区別。過去世代に残るデータ、Compactionの必要性を表示する。機密データの物理削除を安易に保証しない。
- S3/R2等でローカルのような自由な追記を仮定しない。クラウド差分同期はimmutableなチャンクオブジェクト＋条件付きmanifest commitとして設計し、配布時に単一ファイルにexportする。

### 12.2 暗号化・署名

機密データ向けや外部の信頼性が必要な正式版で実装。初期v0.1では未対応。

- 監査されたAEAD（例: XChaCha20-Poly1305、AES-256-GCM）、パスフレーズ対応には適切なKDF（例: Argon2id）。nonce再利用防止、key separation、salt、AAD、KDF制限、鍵管理を明示した暗号仕様を作る。
- メタデータ、ファイル名、抽出テキスト、検索索引、サムネイル、原本を原則として暗号化。外部に残る情報（ファイル長、暗号化フラグ等）を説明する。
- 暗号化前の重複排除は同一アーカイブ内に限定し、アーカイブ間・ユーザー間の情報漏えいを防ぐ。平文digestを不用意に公開しない。
- Ed25519等の署名は署名対象（バージョン、セクション、原本参照、commit）と信頼鍵の検証方式を定義。ハッシュ検証と区別。
- セキュリティレビュー、失敗時の動作、鍵の削除/扱い、改ざんテストを完了するまで機密用途・安全性を宣伝しない。

### 12.3 その他

- 類似する小ファイルのsolid block、辞書圧縮、類似ファイル配置の比較（部分読み込み増幅とのトレードオフを計測）。
- 動画の時刻、音声、画像、3D、PSDのマルチモーダル検索。既圧縮原本の再圧縮はバイト完全復元を必須とし、非可逆変換は原本と別領域。
- FUSE等による読み取り専用マウント。OSごとの制約・配布条件の評価が必要。
- DwarFS Reader互換、Lance連携、ZIP入出力の検討。未対応フォーマットを`.aiarc`に改名するだけの互換性は提供しない。

## 13. テストと性能評価

### 13.1 必須テスト（P1）

| ID | テスト | 合格基準 |
|---|---|---|
| T01 | 通常ファイル、空ファイル、空ディレクトリ、入れ子 | パスと原本digest一致、空も復元 |
| T02 | 重複ファイル・部分重複・重複チャンク | 参照共有と原本復元、誤重複なし |
| T03 | Raw/Zstdの混在、圧縮不向きデータ | 原本一致、codec判定と統計が正しい |
| T04 | `read_range` 境界・跨ぎ・EOF・0長 | 期待したbyte sliceと一致、範囲外拒否 |
| T05 | 計測ReadAt | `list`はDATAを読まない。部分読込は参照対象chunkの格納範囲以外のDATAを読まない（キャッシュ・同時処理の条件を明記） |
| T06 | Footer/Magic/Version/Directory破損、切詰め、末尾余分 | 型付きエラー、panicなし |
| T07 | 偽オフセット、重複セクション、過大サイズ、オーバーフロー、CBOR不正 | 予算内で拒否、危険な確保なし |
| T08 | Zstd破損、過大window/出力、連結フレーム、余分データ、hash不一致 | 読取/検証失敗、悪意ある展開なし |
| T09 | `../`、絶対パス、drive/UNC、symlink、reparse point、予約名、Unicode/case衝突 | 展開先外への書込なし、既存データ変更なし |
| T10 | 既存出力、入力内出力、並列pack、入力変更 | 破壊的上書きなし、検出可能な変更をエラーにする |
| T11 | I/O失敗・中断・容量不足の注入 | 完成していないファイルの公開なし |
| T12 | 未知必須・任意セクション/flags | 必須拒否、対応する未知任意は読み飛ばし、範囲検証は実施 |
| T13 | Fuzz/Proptest | Reader、Directory、CBOR、パス、範囲計算、圧縮検証を対象に初期runでcrashなし。長期的安全性の証明ではない |
| T14 | Golden fixtures | 固定の0.1ファイルを読み、期待metadata/digestと一致。Writerの単純round-tripだけに依存しない |
| T15 | クロスOS交換 | macOS/Linux/WindowsのCLIで互いの成果物を読み、通常ファイルが一致。実際に走った環境を記録 |
| T16 | CLI JSON・stdout/stderr・exit status | documented contractと一致 |

Fuzzは任意入力を安全に扱うための検証。パーサを直接呼ぶfuzz targetを用意し、CIで実行可能な短時間runとローカルの長時間runを分離。未実行の環境は合格扱いしない。

### 13.2 ベンチマークデータセット

| ID | データ | 目的 |
|---|---|---|
| B01 | 小さなテキスト・ソースコード | 多数ファイルのメタデータと圧縮速度 |
| B02 | 複数バージョンのソース/テキスト・素材 | 部分重複排除 |
| B03 | PDF・Office・JSON/JSONL等 | 文書・混在データ |
| B04 | JPEG・PNG・MP4・音声等 | 既圧縮データの不利を測定 |
| B05 | 3D素材・テクスチャ・プロンプトと画像 | クリエイティブ用途 |
| B06 | 固定シードの乱数、0埋め、完全重複、位置ずれ | 最悪/最良ケースの検証 |
| B07 | 10万ファイル以上、100GB級（容量が許す場合） | 大規模・メモリ・ランダムアクセス |

公開可能なデータ、合成データ、正当な利用権のあるローカルデータを用いる。秘密のリポジトリや素材をGitHub等へ送信しない。サイズ・ファイル数・hash・取得元/生成seedを記録する。B07を実行できない場合は未検証とし、小規模結果から保証しない。

### 13.3 公平な測定条件

- 同一データ・同一ハードウェア・ファイルシステム・バージョン。比較コマンド・圧縮設定・スレッド数を記録。
- ZIP Deflate default、tar.zst level3等を基準に、7-Zip/DwarFS/dotRAGは実行可能なものを比較。同等速度条件や同等サイズ条件の比較も行う。競合が持たないAI機能を含めて圧縮性能だけを比較しない。
- BasicとPreview/Intelligenceのサイズ・処理時間を別々に報告。AIモデルの初回ダウンロード・索引作成時間、派生容量も別項目。
- warm/cold cacheを区別。cold cacheが再現できなければ注記。最低3回、可能なら5回測定し中央値とばらつき（p95は十分なサンプルがある場合）を報告。
- pack/extract/full verify/list/range read/検索を区別。すべての方式の原本復元を検証。圧縮時間に検証を含めるかは明示する。
- 記録: 元論理bytes、格納bytes、metadata bytes、index/preview bytes、dedup前後bytes、圧縮率、throughput、wall/CPU time、peak RSS、read amplification、ランダム読込p50/p95、リモート転送量/要求数。
- `compression ratio = logical bytes / archive bytes`、`saving = 1 - archive bytes / logical bytes`。空データはsaving/ratioをnullとする。read amplificationは要求原本byte量に対する実読込byte量（stored/decompressedを区別）で表す。

### 13.4 性能目標（未検証、リリース保証ではない）

| 項目 | 初期目標 | 判定 |
|---|---|---|
| 原本復元 | 100% | ハードゲート。通常ファイル全件BLAKE3一致 |
| 個別取得 | 全体展開なし | ハードゲート。I/O計測で確認 |
| 安全性 | 不正入力を安全に拒否 | ハードゲート。必須テスト合格 |
| 圧縮後サイズ | Basicで対象データセットの標準ZIP以下を目指す | 性能目標。重複なし既圧縮・小ファイルでは負け得る |
| 圧縮/展開速度 | ZIPの2倍以上を目指す | 性能目標。実データ・CPU・設定ごとに評価 |
| Quick Look初期表示 | 500 ms目標 | P2、ローカルの固定測定条件・最初の有用表示 |
| 属性検索 | 100 ms目標 | P3、固定件数のwarm/local |
| FTS | 300 ms目標 | P3、日英の固定queries、結果件数一定 |
| 意味検索 | 1秒目標 | P3、モデルwarm、件数/次元・query embedding時間も記録 |
| 規模 | 10万ファイル / 100GB級を検証 | 環境に応じ実測。未測定なら明記 |

性能目標を満たさない場合、無断でテスト条件を緩めない。ボトルネック、代替設定、トレードオフを報告する。AIなしで既存ZIPに対する魅力がない場合は、設計を再検討する。

## 14. 開発プロセス・完了条件

### 14.1 作業順序

| フェーズ | 実装 | 次へ進む条件 |
|---|---|---|
| P0 | PoC、比較、採用ADR | 正常復元と部分読み込みの検証、結果・制約を記録 |
| P1 | Format 0.1、Core、CLI、テスト、CI | 下記P1の必須ゲートと報告。ここで今回の実装範囲を終了 |
| P2 | macOS、Quick Look、Preview | 実機検証、プレビューなし/異常入力のテスト |
| P3 | Context、FTS、Embedding、MCP | 根拠付き検索、権限/予算テスト、AIなし互換 |
| P4 | HTTP Range、SDK、必要なUI | リモート転送・変更検知の実測と検証 |
| P5 | 更新、暗号化、マルチモーダル、同期等 | 各機能の仕様・セキュリティ評価・復旧テスト |

### 14.2 P0/P1の実装タスク（CodexはIDを使って進捗管理）

- [ ] P0-01: 現状調査、既存README/AGENTS/仕様、環境・Git状態を確認
- [ ] P0-02: Workspace、最小ツールチェーン・依存選定、ADR、README
- [ ] P0-03: SQLite PoC、Zstd/Raw/FastCDC/BLAKE3試作
- [ ] P0-04: サンプル生成、ラウンドトリップ、比較測定、設定決定
- [ ] P1-01: `spec/format-0.1.md`、バイト仕様・エラー・上限・テストベクター
- [ ] P1-02: `aiarc-format` Header/Footer/Directory/CBORの厳格パーサ
- [ ] P1-03: `ReadAt` localと計測実装、Reader `inspect/list/stat`
- [ ] P1-04: chunk/codec/重複排除、Writer、原子的no-clobber公開
- [ ] P1-05: 範囲読込、stream、検証・キャッシュ
- [ ] P1-06: 安全な選択展開とパス処理、I/O失敗処理
- [ ] P1-07: CLIの全必須コマンドとJSON/exit contract
- [ ] P1-08: T01-T16のテスト、Fuzz、Golden fixture、クロスOS CI
- [ ] P1-09: P1性能再測定、PoCとの差・未達目標の整理
- [ ] P1-10: 依存/セキュリティ点検、使用手順、成果報告・次フェーズの論点

ローカル開発では `docs/internal/status.md` で完了チェックと対応コミット/ファイル/テストを追跡し、公開向けの実装・検証状況を `docs/status.md` にまとめる。P2以降のタスクはP1報告後に別途細分化する。

### 14.3 CI・品質ゲート

例（実際のworkspace構成に合わせて確定）：

```bash
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
cargo build --workspace --release --locked
# 導入済みのツールで実行。初期設定・コマンドはREADMEに記録
cargo deny check
cargo audit
# fuzzはnightlyなど必要な実行環境を明示
cargo +nightly fuzz run parse_archive -- -max_total_time=60
```

feature matrix、macOS/Linux/WindowsのCI、ABIテスト（P2以降）を追加する。依存の更新は無関係な一括更新ではなく理由とテストを伴う。CIで失敗を隠すためにテスト削除・警告抑止・検証のモック化をしない。

P1の必須ゲート:

- R01〜R06に対応する実装とテスト、T01〜T16の結果。未実行のクロスOSやFuzzがあれば「P1実装済み・検証未完了」とし、正式な完了とは報告しない。
- 全通常ファイルの復元一致と、DATA全体を展開しない一覧・範囲読み込み。
- 不正ファイル・パス・サイズ・出力衝突・中断への安全な処理。
- 仕様とGolden fixtureの一致。依存選択・ライセンス・既知脆弱性の結果と未解決事項。
- READMEで別の開発者がbuild/pack/list/read/extract/verifyを再現できる。
- 比較データ・コマンド・実測値・性能未達の記録。
- P2/P3の実装は未着手なら未着手と明記。将来機能を空実装で成功させない。

### 14.4 Codex作業ルール

1. 最初に現状と既存指示（AGENTS.md、README、仕様、git status）を確認し、矛盾があれば報告する。既存ユーザーコード/未コミット変更を消さない。
2. 新規開発の場合は現作業ディレクトリにRust workspaceを作る。既存プロジェクトがある場合は適切な差分で進める。無断で別リポジトリやクラウドリソースを作らない。
3. 仮称、拡張子、UTType/Bundle ID、公開ライセンス、OSS公開、商標、課金、クラウド契約は開発者の最終決定事項。仮値でローカル開発可能だが公開・登録は行わない。
4. 仕様変更はADR（背景、代替案、判断、影響、検証）とテストを伴う。重要な仕様変更、セキュリティ要件の緩和、フェーズ拡大は報告し、必要な承認を得る。軽微な実装詳細は合理的な判断で進める。
5. スコープ外のアプリ・外部サービス・APIキー・秘密情報にアクセスしない。認証が必要な場合はブロッカーとして報告。秘密情報をコード、ログ、コミットに含めない。
6. コード変更、テスト、ドキュメントを小さい単位で行う。Git履歴を書き換える、force push、削除、公開、remote作成、push、署名・配布は承認なしに行わない。ローカルコミットは既存ルールと開発者指示に従う。
7. 使えないコマンドや環境がある場合は、利用可能な代替検証を行い、結果の限界を明記。検証していないことを成功扱いしない。
8. 実装に必要な小さな設計判断はADRに残して進める。致命的な不明点、費用発生、安全性低下、ユーザー資産への破壊的変更だけは作業を止めて確認する。

### 14.5 フェーズ完了時の報告テンプレート

```markdown
## Phase X — 実装・検証報告
- ステータス: 完了 / 実装済み・検証未完了 / 未完了
- 対応要件・タスクID:
- 変更ファイルと設計の要点:
- 仕様/ADRの変更（変更理由・互換性）:
- 実行したコマンド・終了コード:
- テスト結果（OS別、実行/未実行/失敗）:
- ベンチマーク結果（データ・条件・実測値、結果ファイルのパス）:
- セキュリティ・ライセンスの確認結果:
- 未実装、既知の制約、ブロッカー、性能未達:
- ユーザーの確認・承認が必要な項目:
- 次のフェーズと推奨タスク:
```

### 14.6 今回の着手指示

本書を読み、次を実施せよ。

1. 現状調査、実装計画、ADRと進捗管理ファイルを作成する。
2. Phase 0を実装・実行し、データに基づく圧縮/チャンク設定を決定する。
3. 安全性・可逆性に関するP0ゲートを満たしたらPhase 1を実装する。P0の比較測定の不足がある場合は不足を記録し、性能主張をしない。
4. Phase 1の必須テスト・CI・性能測定を実行し、仕様とREADMEを整備する。
5. 完了報告テンプレートに沿って結果を報告し、今回の作業を終了する。Phase 2以降を自動的に着手しない。

作業は設計だけで終了せず、実際のコード、実行可能なCLI、テスト、測定結果を作ること。ただし、現時点では正式リリース・外部サービス作成・GitHubへの公開は依頼範囲外である。

## 15. 参照資料

公開資料（上流仕様・ライセンス・採用する版は実装時に再確認すること）。本書の独自バイナリ仕様、初期パラメータ、性能目標は以下の製品仕様ではなく、本プロジェクトの提案である。

### 競合・参考技術

- dotRAG: https://dotrag.com/ / https://github.com/todience/dotrag-releases/blob/main/FORMAT-SPEC.md
- DwarFS: https://github.com/mhx/dwarfs / https://github.com/mhx/dwarfs/blob/main/doc/dwarfs-format.md
- Lance: https://lance.org/format/ / https://lance.org/format/table/ / https://github.com/lance-format/lance
- SQLite Archive: https://www.sqlite.org/sqlar.html
- SQLite FTS5: https://www.sqlite.org/fts5.html
- SQLiteの不信入力対策: https://www.sqlite.org/security.html
- SQLiteのライセンス: https://www.sqlite.org/copyright.html

### 実装技術

- Zstandard: https://github.com/facebook/zstd
- FastCDC Rust実装: https://github.com/nlfiedler/fastcdc-rs
- BLAKE3: https://github.com/BLAKE3-team/BLAKE3
- CBOR (RFC 8949): https://www.rfc-editor.org/rfc/rfc8949
- Apple Quick Look UI: https://developer.apple.com/documentation/quicklookui/
- Apple Quick Look Thumbnailing: https://developer.apple.com/documentation/quicklookthumbnailing/
- Apple Uniform Type Identifiers: https://developer.apple.com/documentation/uniformtypeidentifiers/
- MCP: https://modelcontextprotocol.io/ / https://github.com/modelcontextprotocol/rust-sdk
- HTTP Range: https://www.rfc-editor.org/rfc/rfc9110.html
- Cloudflare R2: https://developers.cloudflare.com/r2/api/workers/workers-api-reference/

---

## 最終的な開発判断

圧縮アルゴリズムの発明ではなく、可逆保存、部分読込、AI用コンテキスト、プレビュー、信頼性を同一の独自コンテナに統合する。初期段階ではCoreを小さく保ち、既存技術の再利用を優先する。設計の価値は実装と測定で確認し、正式仕様は相互運用性・安全性の検証後に確定する。
