# macOSで作成した索引付きアーカイブの原本照合

2026-12-14（JST）。開発版で作成した[合成Basic](../fixtures/indexed-policies.aiarc)は1,208バイトで、テキスト3件と検索索引を収録しています。アーカイブのSHA-256は `f83e09dac347a33614e90d3184743ddc3d8b7bc21a5e27a754ede1c3d1870e18` です。macOS配布版（ビルド27）と公開中のCLIは任意の索引セクションを読み飛ばし、元の3ファイルを読めます。[互換性の記録](../benchmarks/results/desktop-read/macos-app-compatibility.json)

## Codexによる直接検索

[READMEの例](../README.ja.md#検索索引を1ファイルに内蔵)の引用を手元で照合するには、RustとCコンパイラがあるMacで、リポジトリ直下から次のコマンドを実行します。

```sh
cargo build --release --locked -p aiarc-cli --features mcp
cli=./target/release/aiarc
sample=fixtures/indexed-policies.aiarc
"$cli" verify "$sample" --full
"$cli" search "$sample" "破損品の返品期限" --mode literal --prefix docs --allow-scan --json
"$cli" read "$sample" --path docs/returns.txt --offset 13 --length 56 | shasum -a 256
```

公開中のCLIは `bounded_original_literal` で範囲内の原本を走査します。`index_status` が `missing` でも検索でき、`scope_coverage.complete` が真になります。範囲は先頭を0として終端を含みません。SHA-256は末尾の改行を除いた引用部分の値です。

| 検索語 | 原本のパス | 一致範囲 | 引用範囲 |
| --- | --- | --- | --- |
| 破損品の返品期限 | `docs/returns.txt` | `[13,37)` | `[13,69)` |
| dispatch cutoff | `docs/shipping.txt` | `[21,36)` | `[17,50)` |

- 「破損品の返品期限は受領後14日以内です。」のSHA-256は `d9d6c37f0b619dfabe8e28d8b825097e3a5adf4196829112cb782083eda0958a`。
- “The dispatch cutoff is 17:30 JST.” のSHA-256は `4ccb4b2092f166b96780d5efb484004ca9df04e1d03ac2c97ed5078389584af1`。

開発版では、Codex CLI 0.177.4のMCP接続に1ファイルだけを登録しました。BasicとPreviewの各形式について日英の初回・再検索、合計8件で内部パス・バイト範囲・引用文・SHA-256が一致しました。ツールを直接呼び出した結果で、モデルの回答生成は含みません。[Basicの原票](../benchmarks/results/desktop-read/macos-codex-basic.json)・[Previewの原票](../benchmarks/results/desktop-read/macos-codex-preview.json)・[開発版の検索ベンチマーク](desktop-embedded-search.md)
