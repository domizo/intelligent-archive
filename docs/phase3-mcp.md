# Phase 3　ローカルMCPサーバー

このページは当初の9ツールでの試験記録。Basicを直接読む現行の11ツール、原本と派生情報の選び方、索引・セッション上限は[直接アクセス契約](../spec/ai-access.md)に記録する。

`aiarc mcp serve` は公式Rust SDK rmcp 3.12.1のstdioトランスポートを使う。オペレーターが起動時に指定した1〜4本のアーカイブを一度開き、それぞれにセッション限りのランダムUUIDを割り当てる。クライアントはこのIDとアーカイブ内のパスまたはfile IDでアクセスする。サーバーはツールが動作する前後に開いたファイルの同一性を確認する。原本を変更すると、そのハンドルでの以降の操作は拒否される。[Rust SDK](https://docs.rs/rmcp/3.12.1/rmcp/)・[実装](../crates/aiarc-mcp/src/lib.rs)

## ローカルビルドと登録

プロジェクトのルートで実行する。作例ではテキスト `hello` を含む固定ベクトルを使用し、検索索引を付けた新しいアーカイブを専用の一時ディレクトリに作成する。

```sh
cargo build --release --locked -p aiarc-cli --features mcp
aiarc_bin="$PWD/target/release/aiarc"
aiarc_demo=$(mktemp -d)
aiarc_demo=$(cd "$aiarc_demo" && pwd -P)
"$aiarc_bin" index "$PWD/fixtures/preview-1.aiarc" --include docs/a.txt \
  --summaries --output "$aiarc_demo/example.aiarc"
```

Codexへの登録、確認、解除は次の順に行える。下記の例は一時ディレクトリにある検証用のCodex設定を使う。この環境での実測にはChatGPTアプリ同梱の `/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex` を使用した。[Codex公式MCP手順](https://developers.openai.com/codex/mcp/)

```sh
aiarc_test_config="$aiarc_demo/codex-config"
mkdir "$aiarc_test_config"
env CODEX_HOME="$aiarc_test_config" codex mcp add archive-demo -- \
  "$aiarc_bin" mcp serve --allow-archive "$aiarc_demo/example.aiarc"
env CODEX_HOME="$aiarc_test_config" codex mcp get archive-demo --json
env CODEX_HOME="$aiarc_test_config" codex mcp list --json
env CODEX_HOME="$aiarc_test_config" codex mcp remove archive-demo
```

`--allow-archive` は繰り返し指定できる。`--model apple-word-en` など、対応するローカルモデルIDを起動時に選べる。未導入モデルを指定した場合も属性・全文検索は利用できる。検索時の `allow_fallback` で代替経路を許可すると、その経路と欠落を応答に含める。

## ツール

| ツール | 契約 |
|---|---|
| list_archives | 許可済みIDと表示名を返す。 |
| inspect_archive | 構造検証済みの件数・サイズ、形式カテゴリ別件数、プロファイル、索引・ベクトルの状況、モデル、読み取り量を返す。初回の索引状態は `not_loaded` または `missing`。 |
| list_files | 内部パスのprefix、直前の `next_cursor`、件数を指定。各行にget_metadataと同じ属性を含む。1ページ最大100件。長いパスのページは応答予算に合わせて早く区切る。 |
| get_metadata | ファイルIDまたはパスのどちらか1つで、正本パス・サイズ・拡張子・形式カテゴリ・digest・属性を取得する。ユーザータグの保存状況を `tags_state: not_stored` で示す。 |
| get_summary | 保存済みの任意のファイル要約を返す。アーカイブ単位の要約や未生成の要約では `not_stored` を返す。 |
| search | metadata / literal / fulltext / semantic / hybrid / auto。最大50件。内部prefix、拡張子、サイズ、明示的フォールバックを指定可能。根拠・経路・coverage・切り詰め・推定トークン数を含む。 |
| read_text | 索引のUTF-8抽出テキストを最大64 KiB取得。segment IDは任意。cursorは指定対象の先頭からのUTF-8バイト数で、次のcursorを返す。 |
| read_range | 原本の半開バイト範囲を最大256 KiB取得し、該当チャンクを検証。バイト長・正本digest・locator・Base64表現を返す。 |
| get_preview | 格納済みの表示データを検証して、種類、生成器、正本digest、状態、Base64表現を返す。 |

各ツールはMCPの `readOnlyHint=true`、`openWorldHint=false` を宣言する。stdoutにはMCPメッセージを出力し、診断にはstderrを使う。任意ホストパス、外部URL、シェルコマンド、データ変更を受け付けるツールはない。アーカイブ内の文章は文字列として返す。モデルを使うクライアントは、その文字列を不信入力として扱う。[ツール定義](../crates/aiarc-mcp/src/input.rs)

## 読み取りと時間の制限

| 単位 | 上限 |
|---|---|
| 1リクエストの入力フレーム | 16 KiB。SDKが改行区切りで制限を適用する。 |
| 1ツールの応答 | JSON-RPCのID・エンベロープとBase64・エスケープを含め512 KiB以内。 |
| 開くときの構造読み取り | メタデータ4 MiB、デコーダ作業予算32 MiB、物理I/O 8 MiB・256回、15秒。プロセス全体のRSSは別途必要。 |
| 1ツール実行時の物理I/O | 8 MiB・256回。最初に内容索引が必要な操作のみ、検証用SQLiteセクションの読取り予算を64 MiB追加する。 |
| 応答期限・並行数 | 3秒、同時に全体で2件、1アーカイブにつき1件。処理中はbusyを返す。 |

タイムアウトまたはキャンセル時は応答を打ち切り、実際のブロッキング処理が終了するまで同時実行枠を保持する。OSのI/Oを強制終了する仕組みは使用しない。読み取り上限の計測はCoreのReadAtで行う。SQLiteやOS内部のI/Oはこの数値に含まれない。[予算実装](../crates/aiarc-mcp/src/budget.rs)

## 実機検証

macOS arm64上でrelease CLIを起動して実際のstdio通信を検証した。固定fixtureの開封は4回・569 Bで、正本DATAとSQLite索引は各0 B。概要（Markdown 1件、その他1件）・属性検索・ファイル一覧・個別属性の追加I/Oは0 B。最初のファイル要約要求が索引49,152 Bを1回で読み、以降の温まった全文検索は0 Bだった。262,144 Bの原本を往復した最大応答は350,247 Bだった。

9ツールの一覧と呼び出しを確認し、未許可ID、ファイルIDとパスの重複、上限超過、開封後のファイル変更を含む18件を拒否した。期限切れと物理I/O回数超過の単体試験も2件合格。アーカイブ内に置いた指示文は原本と一致するテキストとして返り、副作用の検査用ファイルは作られなかった。別に、未導入の `apple-sentence-en` 指定で全文検索が利用でき、明示許可時の意味検索が `fts5_trigram` へ切り替わることを確認した。

Codex CLI 0.174.0-alpha.17の一時設定に登録し、実際のCodex app-serverによる9ツールの検出と、一覧→日本語全文検索→ヒットの原本範囲の照合に成功した。ローカルの一時セッションを使い、モデル推論ターンは0回。登録解除後に空の設定を確認した。以下の検証は合成資料と一時ディレクトリを作り、終了時に片付ける。

```sh
cargo test --locked -p aiarc-mcp
python3 crates/aiarc-mcp/tests/stdio.py target/release/aiarc
python3 crates/aiarc-mcp/tests/codex_client.py \
  /Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex target/release/aiarc
```

[実通信試験](../crates/aiarc-mcp/tests/stdio.py)・[Codexクライアント試験](../crates/aiarc-mcp/tests/codex_client.py)
