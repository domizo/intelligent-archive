# Codexとgpt-oss-20bのローカル検証

日常利用用の起動コマンドと停止方法を別ページに記載した。[使い方](codex-local-usage.md)

2026-12-09。DA-T18の追試は完了（100%）。macOS 26.6.2（Apple M3 Max）で、Codex CLI 0.174.0-alpha.17、llama.cpp 1.1.1（build 12977、`1579b0254`）、既に導入済みの `gpt-oss-20b-MXFP4.gguf` を使用した。PATH上のVoltaランチャーは実行ファイルを見つけられなかったため、前回と同じ版のCodexをChatGPT.app内の実行ファイルから起動した。

## 原因

CodexはResponses APIリクエストの `mcp__archive` 名前空間に4個のアーカイブ用ツールを含めていた。llama.cppのログには `unsupported Responses tool type 'namespace' skipped` が記録された。モデルは単独の関数として届いたMCPリソース一覧を呼び、アーカイブ用ツールは呼ばなかった。通常の関数に変換するだけの試行では、`search` の `mode` 列挙値に含まれる `null` をHarmonyテンプレートの `join` が処理できずHTTP 500になった。[llama.cppの該当実装](https://github.com/ggml-org/llama.cpp/blob/1579b0254/tools/server/server-chat.cpp)・[Codexの名前空間に関する報告](https://github.com/openai/codex/issues/23186)

試験用のループバック中継で、アーカイブ用ツールの定義と履歴を通常の関数名へ変換し、ストリームで返る関数名をCodexの名前空間に戻した。モデルに表示するスキーマでは、nullableな単一型と列挙値、読み取り引数の `oneOf` を調整した。Codex自身が本物のstdio MCPへツールを実行し、そのMCPが元の引数スキーマと読み取り制限を適用した。[設計判断](adr/0040-codex-local-responses.md)

## 実測結果

| 条件 | 結果 |
|---|---|
| リクエストをそのままllama.cppへ転送 | HTTP 200。CodexはMCPリソース一覧を2回呼び、アーカイブ用ツールの実行は0回。 |
| 名前空間のみ変換 | HTTP 500。Harmonyテンプレートの列挙値の処理で停止。 |
| 名前空間・モデル表示用Schemaを調整し、呼び出し方を記した質問を使用 | 9.477秒で正答。Codexが一覧→属性検索→原本テキスト→原本範囲を取得。 |
| 同じ調整で、ツール名・検索語・内部パスを含まない質問を使用 | 6.204秒で正答。Codexが同じ4ツールを選び、最初の原本テキスト取得の失敗から自動で再試行。 |

2回とも、回答は `hello`、内部パスは `docs/a.txt`、改行込みの半開区間は `[0,6)` だった。検索・テキスト取得・バイト範囲取得のパス、ファイルID、原本BLAKE3が一致し、原本範囲のBase64を復元した6バイトは `aiarc read` で独立に読んだ `hello\n` と一致した。属性検索の原本DATA読み込みは0バイト。原本は標準出力とMCP応答にだけ返り、アーカイブのSHA-256は前後で一致した。Codexによるシェル実行、ファイル変更、Web検索は0件。[機械可読の証跡](../benchmarks/results/ai-direct-codex-exec.json)

同じMacで `cargo fmt`、Clippy、workspaceの既定・全機能テスト、Releaseビルド、stdio回帰（拒否27ケースを含む）に合格した。成功した構成には試験用の中継が必要で、今回の確認範囲は表のバージョンとBasicの属性検索・原本照合。

## 追試方法

ビルド済みのMCP対応CLI、ローカルのCodexと `llama-server`、導入済みのGGUFを使う。変数は実行するMac上の各バイナリとモデルに合わせる。テストはリポジトリに以前からあるBasic 0.1の固定ベクトルを直接開き、期待した原本は独立した `aiarc read` で標準出力に取得する。

```sh
cargo build --release --locked -p aiarc-cli --features mcp
codex_bin="/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
llama_bin="$(command -v llama-server)"
model="/path/to/gpt-oss-20b-MXFP4.gguf"
python3 -B crates/aiarc-mcp/tests/codex_exec.py \
  "$codex_bin" target/release/aiarc "$llama_bin" "$model" target/codex-exec-local.json
```

Codexの設定と認証は試験専用の一時領域に作成する。Codexと推論サーバーのネットワーク接続はmacOSのサンドボックスで各ループバックポートに限定する。必要なら `--relay-port` で連続する2ポートの開始番号を変更できる。[再現スクリプト](../crates/aiarc-mcp/tests/codex_exec.py)
