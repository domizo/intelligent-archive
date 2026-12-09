# Phase 5　ZIPとBasic 0.1の双方向変換

`experiments/zip_exchange.py` を追加した。`import` でZIPからBasic 0.1を作り、`export` でBasic 0.1からZIPを作る。パス、空ディレクトリー、通常ファイルの原本バイトを照合できる。出力は変換と検査が終わってから新規ファイルとして公開する。[設計判断](adr/0027-local-zip-exchange.md)・[変換コード](../experiments/zip_exchange.py)

## 相互運用の結果

2026-12-08、macOS 26.6.2 arm64／APFSと、Docker Desktop内のLinuxKit 7.0.14／Debian 12.15 x86_64ユーザー空間で検証した。macOSはCPython 3.11.11、Linuxは3.11.2。macOSの試験は外部通信を遮断し、Linuxはネットワーク・capabilityなしで非root起動した。[統合試験](../tests/phase5/zip_exchange.py)・[実測JSON](../benchmarks/results/phase5-zip-exchange.json)

| 確認項目 | 結果 |
|---|---|
| ZIP→Basic→ZIP→Basic | 両OSで5ファイル・2,484バイトと3ディレクトリーを全件照合。日本語、空ファイル、明示的な空ディレクトリー、ZIPに記録のない親ディレクトリーを含む |
| 同一試料での出力 | 初回のBasic、書き出したZIP、再取り込みBasicのSHA-256がmacOSとLinuxでそれぞれ一致 |
| macOSとLinuxの受け渡し | Macで作ったZIPとBasicをLinuxで変換。返却された両形式をMacで再検証し、それぞれ3ファイルと2ディレクトリーが一致 |
| 既存ツールとの交換 | 両OSで出力ZIPが `unzip -t` に合格。Macの `bsdtar` が作成したZIPを変換。署名あり・なしの32ビットデータ記述子と、CP437・CP932・UTF-8の明示指定を両OSで照合 |
| Macでの追加試験 | 空アーカイブの往復、辞書付きBasicの4ファイルのZIP出力、UTF-8フラグなしで日本語名を書いたMac標準の `zip` の明示取り込みに合格 |

合成試料1回の変換はmacOSで取り込み55.4 ms・書き出し55.6 ms、Linuxの試験環境では281.6 ms・269.3 msだった。試作・Coreの起動、検証、一時ファイルの処理を含む。元のZIPは780 B、Basicは983 B、出力ZIPは990 Bだった。出力ZIPは暗黙だった親も明示する。

## 安全性と対応範囲

- 両OSで、親・絶対パス、文字正規化や大文字小文字の衝突、シンボリックリンク、FIFO、破損、暗号化、宣言長を超えるDeflate、展開容量超過など19件のZIPを拒否し、破損したBasicからの出力も拒否した。
- 既存出力とダングリングシンボリックリンクを保護した。同じ出力先へ2処理を並行実行した場合は、両方向とも片方だけが完全な成果物を確定した。macOSの追加試験で出力親のシンボリックリンクと変換途中の差し替えも拒否した。
- 単一ディスクのZIP32、Stored・Deflate、通常ファイル・ディレクトリーに対応する。物理入力256 MiB、論理原本128 MiB、一覧は暗黙の親を含む8,192項目、ZIPのセントラルディレクトリーは4 MiBまで。ZIP64・分割・暗号化ZIPと、スナップショット0.2・暗号化0.3からのZIP出力は対象外。
- ZIPのDOS日時はUTCとして扱い、出力ではZIPの日時範囲・2秒刻みに従う。権限は安全な通常ファイル・ディレクトリーへ正規化する。ZIPとBasicのコンテナ固有の拡張メタデータは今回の照合範囲外。Windows実機と大規模実データでの性能は未検証。
- Rust workspaceのfmt、既定・全機能のClippy、releaseビルドが合格。テストは既定61件・全機能62件が合格し、各構成で個別起動用のHTTP TLS試験1件を除外した。Rust依存312件をローカルRustSec DBと照合し、該当は0件だった。

## 使い方と再実行

Python 3.11以降と既存の `aiarc` CLIを用意する。出力には、実体のあるディレクトリー内の新しいファイル名を指定する。

```sh
cargo build --release --locked --offline -p aiarc-cli
python3 -B experiments/zip_exchange.py --aiarc target/release/aiarc import sample.zip sample.aiarc
python3 -B experiments/zip_exchange.py --aiarc target/release/aiarc export sample.aiarc restored.zip
python3 -B tests/phase5/zip_exchange.py target/release/aiarc --json target/phase5-zip-results.json
```

UTF-8フラグのないZIPで生成元の文字コードが判明している場合は、`import --metadata-encoding utf-8 sample.zip sample.aiarc` のように指定する。`cp437`、`cp932` も指定できる。UTF-8フラグのある名前は常にUTF-8で読む。

両OSの試験結果、ローカル往復・OS間交換の合成アーカイブ、依存監査とソースのハッシュを保存した。証跡ZIPのSHA-256は `1059ed1a7f7802c0af123c69d6fe14e0350901f946360801e0f5a32bb570a2b2`。
