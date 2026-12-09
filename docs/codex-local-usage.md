# macOSで既存のBasicアーカイブをCodexから読む

`script/local_codex.py` にアーカイブと質問を渡すと、ローカルのgpt-oss-20bとResponses API中継を起動し、`codex exec` がアーカイブ内を検索する。Codexは許可した1件のアーカイブに読み取り専用MCPでアクセスする。パスはアーカイブ内の相対パスで、バイト範囲 `[start,end)` は終端を含まない。

## 起動

macOS、Python 3.10以降、Codex CLI、`llama-server`、ダウンロード済みのgpt-oss-20b GGUF、MCP対応の `aiarc` を使用する。下のコマンドはリポジトリのルートで実行する。

```sh
cargo build --release --locked -p aiarc-cli --features mcp
python3 script/local_codex.py fixtures/basic-0.1.aiarc \
  'Search by file name for the .txt document in the archive, then verify what it says against the original bytes. Include the internal path and the half-open byte range, including the newline.'
```

手元のファイルを使う場合は、最初の引数をそのファイルへのパスにする。空白のあるパスは引用符で囲む。索引なしのBasicではファイル名・拡張子の検索に属性を使い、本文の検索では質問に対象フォルダまたは拡張子を含める。

既定では、ChatGPT.app同梱のCodexがあればそちらを使用する。別の実行ファイルは `--codex`、`--aiarc`、`--server` で指定できる。LM Studioの既定の場所にGGUFがある場合、モデルの指定は省略できる。別の場所にある場合は `--model "/path/to/gpt-oss-20b.gguf"` を付ける。質問の引数に `-` を渡すと標準入力から受け取る。`--json` を付けると、回答とMCP呼び出しを含むCodexのJSONL出力を受け取れる。

## 停止

回答が終わると中継と今回起動した推論サーバーが停止する。モデルの起動中や回答待ちに中断するには、そのターミナルで **Ctrl+C** を押す。親プロセスへのSIGTERMも同じ後片付けを行う。中断時の終了コードは130。再開する場合は同じコマンドを実行する。

Codexの設定とループバック認証は実行ごとの一時領域で管理し、終了時に削除する。Codexと推論サーバーの通信はmacOSのサンドボックスでループバックに限定する。推論サーバーはこのコマンドで起動した専用インスタンスを使う。原本はMCPの応答として受け取り、アーカイブの書き換えや展開は行わない。

## 実機で確認した内容

macOS 26.6.2、Codex CLI 0.174.0-alpha.17、llama.cpp 1.1.1 build 12977、`gpt-oss-20b-MXFP4.gguf` で検証した。

| 既存のアーカイブ | 実際の検索 | Codexが示した原本 |
|---|---|---|
| Basic 0.1固定ベクトル | `.txt` の属性検索 | `docs/a.txt` の `[0,6)` に `hello\n` |
| 辞書付きBasic 0.1固定ベクトル | `.txt` に限定した本文のリテラル検索 | `plain.txt` の `[9,20)` に `independent` |

辞書付きアーカイブは空白・日本語・絵文字を含むパスで試した。両回答のバイト列は `aiarc read` で別に取得した原本と一致し、アーカイブのSHA-256も既存の固定値と一致した。通常のターミナル表示とJSONLの両方で確認した。Codex起動後のSIGINTと推論起動中のSIGTERMでは、終了コード130、子プロセスの停止、ループバック待受と一時作業ディレクトリの消失を確認した。[検証証跡](../benchmarks/results/ai-direct-codex-local-runner.json)

[中継が必要な理由とバージョン](codex-local-model.md)・[設計判断](adr/0040-codex-local-responses.md)
