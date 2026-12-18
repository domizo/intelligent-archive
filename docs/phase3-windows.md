# Phase 3のWindows実機検証

2026-12-08 09:27:38 JST、前回と同じWindows 11 x64実機（ビルド22631）の固定NTFS上で、依頼された3項目がすべて合格した。MacでクロスビルドしたCLIと、読み取り専用MCPのサーバー・テストクライアントをWindowsで実行した。実機の終了コードは0。Macに戻した実行ログと未加工の応答を、作成元アーカイブと照合した。

## 日英の全文検索

Macで作成したアーカイブをWindowsのCLIで `verify --full` した後、CLIとMCPの両方で同じ語を検索した。双方で、1位のファイル・検索経路・原本の識別情報がMacでの検索結果と一致した。

| 検索語 | 1位 | SQLite FTS5の検索経路 |
|---|---|---|
| `dog` | `animals.txt` | `fts5_unicode61` |
| `鉱石の` | `ja.md` | `fts5_trigram` |

## モデルがない場合のフォールバック

Windowsでは登録された3モデルがすべて利用不可だった。アーカイブにはMacで生成した `apple-word-en` のベクトルが1件ある。同モデルで `dog` の意味検索を要求すると、フォールバック無効時はCLIが終了コード4、MCPがツールエラー（`isError: true`）を返した。フォールバックを明示的に許可すると、両方が `semantic_unavailable` と実際の検索経路 `fts5_unicode61` を返し、`animals.txt` が1位になった。

## MCP経由での原本照合

Windows上でstdio接続を確立し、`search` が返したファイルIDと本文範囲を `read_range` に渡した。さらに、既知の原本から求めた検索語の位置を指定し、該当部分だけを取得した。Macで返答のBase64をデコードし、UTF-8原本の全文と検索語部分の計4範囲をバイト単位で照合した。各応答の出典ダイジェストも一致し、すべて `is_derived: false`、`verified: referenced_chunks` だった。位置は0始まりで終端を含まない。

| 原本 | 全文の範囲 | 検索語の範囲 | 照合結果 |
|---|---|---|---|
| `animals.txt` | `[0, 34)` | `[2, 5)` → `dog` | 両範囲一致 |
| `ja.md` | `[0, 49)` | `[18, 27)` → `鉱石の` | 両範囲一致 |

## 比較元

前回のMac→Linux交換で保存した `exchange/mac-english-vector.aiarc` を使用した。サイズは49,811 B、SHA-256は `b0f5abd78b215eda7682e768cea8219f71a730915860956df3c04e100fc4a9a4`。Windowsで使用したアーカイブのSHA-256も一致した。Macでは索引化前の合成原本と、Basic CLIがアーカイブから取得したバイト列も照合した。

| 原本 | UTF-8長（改行を含む） | 原本のBLAKE3 |
|---|---:|---|
| `animals.txt` | 34 B | `41e57dc764d6437a9b5a2f0638198e5ff6b4fc421083817c35b307fa0975d965` |
| `ja.md` | 49 B | `96e89123d9641a3fba794ff77224c915448bd5a7c3caea481c9d61b6eb0296ac` |

## 実行環境と証跡

Windows APIでネイティブAMD64の実行（`IsWow64Process2`）、固定ドライブ上のNTFS、指定IPのローカル割り当てを確認した。テストには同梱のCPython 3.13.17を使用した。Windows実機での今回の範囲はCLIとMCPの相互運用である。macOSではfmt、全featureのClippyとworkspaceテスト46件、releaseビルドも成功した。

| 保存物 | SHA-256 |
|---|---|
| 照合資料一式 `phase3-windows-2026-12-08.zip` | `72a16aa37273929cf02d0d5ca37d1acdf9efa4026d78fb74123ddbcf33f52857` |
| Windowsから返却された未加工の結果ZIP | `a763e8777b18d8b39204be4685972566b8cb380b00df09754ca024e5d164f646` |
| Windowsで使用したキットZIP | `8c63b87c3dc242c94206d9b273b9d1b02d6f099446008b70fc6dca03db7f6a55` |
| MCP機能付きWindows版CLI | `bd556f16e8589817da3b346de0f42aad997e40b50391aa595b8142c41293259b` |

保存した証跡をMacで再照合するには、プロジェクトのルートから次を実行する。

```sh
python3 tests/windows/check_phase3.py --evidence docs/internal/evidence/phase3-windows-2026-12-08.zip
```

## Windows実機での再実行

Windows x64用のMCP機能付きreleaseと検証キットは、R06で使用したLLVM-MinGWの環境変数とキャッシュ済みの依存を使い、Macで次のように生成できる。[クロスビルド環境](windows.md#クロスビルド)・[キット作成プログラム](../tests/windows/phase3_package.py)

```sh
cargo build --locked --offline --release -p aiarc-cli --features mcp --target x86_64-pc-windows-gnullvm
python3 tests/windows/phase3_package.py
```

1. Macで生成した `target/phase3/windows-kit` フォルダーを、Windowsのユーザーが書き込めるローカルフォルダーへコピーする。
2. Windowsで `START-PHASE3.cmd` を起動する。キットにはWindows x64用CLI、Python組み込みランタイム、合成アーカイブと検証プログラムが入っている。
3. 実行後に選択される `phase3-…-results.zip` をMacに戻す。MCP機能付きMac版CLIをビルドした環境で、`python3 tests/windows/check_phase3.py <返却ZIPのパス>` を実行する。Mac側の照合プログラムが、実行環境、アーカイブ、検索経路、原本の範囲を確認する。[Windows側の試験](../tests/windows/phase3_probe.py)・[Mac側の照合](../tests/windows/check_phase3.py)
