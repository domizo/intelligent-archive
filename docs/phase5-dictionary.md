# Phase 5　小ファイルの4 KiB辞書圧縮

2026-12-08、`aiarc pack --dictionary FILE` を追加した。4 KiB以下のチャンクを既存のlibzstdで個別圧縮し、通常のZstandardまたはRawより短くなる場合に辞書を使う。使われた辞書はアーカイブに1個格納する。辞書を使わないアーカイブは従来のBasic 0.1と互換で、辞書を指定しても使用されたチャンクがなければ従来とバイト単位で同じ出力になる。[形式](../spec/format-0.1.md#zstandard辞書圧縮)・[ADR 0018](adr/0018-small-file-dictionary.md)

辞書付きのアーカイブは、現行CLIの一覧・部分読み取り・展開・完全検証で扱える。辞書対応前のCLIは必須機能として終了コード4を返す。Snapshot 0.2へ取り込む場合は、辞書を使わずに再作成する。0.3の暗号化と分離署名は、辞書を含めたアーカイブ全体に適用できる。

## 容量と部分読み込み

macOS 26.6.2 arm64、APFS、Rust 1.100.1のリリースCLIで測定した。比較はどちらもbalanced。辞書は試料と重複しない合成ファイルからpython-zstandard 0.25.0（Zstandard 1.5.7）で学習した。2,526ファイルを両方式で展開し、パスと全バイトを原本と照合した。表の総容量は辞書・メタデータ・Directory・Footerを含む。[実測JSON](../benchmarks/results/phase5-dictionary.json)

| 試料 | ファイル数 | 通常Basic | 辞書付き | 全体の削減率 | 辞書付きチャンク数 |
|---|---:|---:|---:|---:|---:|
| B01 | 256 | 46,121 B | 42,236 B | 8.42% | 256 |
| MIXED | 2,270 | 1,214,235 B | 682,672 B | 43.78% | 1,792 |

前回測定の同じ合成試料ではZIPがB01で41,274 B、MIXEDで1,140,952 Bだった。実装後の辞書付きはB01でZIPより962 B大きく、MIXEDで458,280 B小さい。ネットワーク遅延と実業務データでの効果は未測定。[ZIPの基準測定](phase5-small-files.md#現行アーカイブの基準測定)

| 独立固定ベクトルでの操作 | 追加のDATA | 追加の辞書 |
|---|---:|---:|
| 開く・一覧・stat・inspect | 0 B | 0 B |
| Rawファイルを読む | 6 B | 0 B |
| 通常のZstandardファイルを読む | 51 B | 0 B |
| 最初の辞書付きファイルを読む | 29 B | 4,096 B |
| 別の辞書付きファイルを同じReaderで読む | 29 B | 0 B |

Rustの `ReadAt` に渡った要求を計測した。チャンクキャッシュを無効にしても辞書は再利用された。同時に最初の2ファイルを読み始める試験でも辞書の取得は1回だった。アーカイブに格納された辞書には学習素材の断片が残り得る。

## 全展開時間の追加測定

macOS 26.6.2 arm64のローカルAPFSで、上と同じ4アーカイブを使用した。形式ごと・試料ごとに36回測定した。各ラウンドでウォームアップし、組ごとに実行順を反転させた。毎回新しいプロセスから未使用のパスに全展開し、CLI起動から終了までの壁時計時間を計測した。144回の計時と24回のウォームアップのすべてで、計時後に全パス、原本バイト、モード、mtimeを照合した。OSのページキャッシュは保持した。[全試行のJSON](../benchmarks/results/phase5-dictionary-extract-apfs.json)

| 試料 | 通常Basic 中央値 / p95 | 辞書付き 中央値 / p95 | 各組の辞書 / 通常比の中央値 |
|---|---:|---:|---:|
| B01 | 26.86 / 34.95 ms | 26.92 / 36.81 ms | 1.011 |
| MIXED | 112.44 / 143.42 ms | 109.05 / 132.97 ms | 0.974 |

B01の中央値はほぼ同じで、MIXEDの辞書付きは約3%短かった。試行間のばらつきに対して差が小さく、この条件では大幅な速度差を確認できなかった。測定JSONのSHA-256は `79eadf20d4ad8eaf0ced1c159f511dbed8516c7c32c1acce1aef82a16bd25323`。

## 検証結果

- macOSのCLI統合試験7群が合格。必須フラグ、形式、辞書のハッシュとID、複数フレーム、出力競合を検査した。強制終了を含むSnapshot回帰16群と、端末の非表示入力を含むProtection回帰16群も合格。
- macOSのRustテストは既定61件と全feature 62件が合格。いずれも個別起動用のHTTP TLS試験1件を除外。fmt、Clippy、リリースビルド、手元のRustSecデータベースを使った依存監査が成功した。依存は追加していない。
- 固定ベクトルを種に追加したReaderのファズ実行は611,967入力を処理し、クラッシュなしで終了した。
- Intelligenceの索引作成・再作成後に固定ベクトルの原本4件と辞書を含む元のセクションを照合した。Wasmのreleaseビルド後、Node.jsとメモリ上のファイル読み込みアダプターで一覧・2回の辞書付き読み取り・完全検証を確認した。
- ネットワークを無効にしたローカルDocker DesktopのDebian 12 x86_64／ext4で、CLIのリリースビルドと統合7群が合格した。macOS→Linuxは3原本、Linux→macOSは25原本と指定範囲が一致し、両方向で完全検証に合格した。
- Windows x64はクロスビルドが成功した。WineはホストのIPC制限でCLIの起動前に停止したため、後続のWindows実機で検証した。

## Windows実機の追加検証

2026-12-08、前回と同じWindows 11 x64実機（ビルド22631、CPython 3.13.17）の固定NTFSで6/6群が合格した。Win32 APIでネイティブx64プロセスと固定NTFSを確認した。Windows Appでデスクトップまで接続できたが、自動操作では貼り付けが無効だったため、検証キットの転送と起動は手動で行った。返却ZIPの実行ログ、バイナリと入力のハッシュをMacで照合し、Windows製のアーカイブを完全検証・展開した。

| 受け手 | 入力 | 原本の照合 |
|---|---|---:|
| Windows | 独立固定ベクトル | 4/4件 |
| Windows | macOS製の辞書付きアーカイブ（4,842 B） | 3/3件 |
| macOS | Windows製の辞書付きアーカイブ（17,448 B） | 25/25件 |

すべての入力で完全検証と指定範囲の照合が合格した。旧版CLIは従来のBasicを読み、辞書が実際に使われた入力では終了コード4を返した。辞書を指定しても使われない場合の出力は通常Basicと全バイトが一致した。作成・展開先が既にある場合は終了コード7を返し、既存の内容は保たれた。辞書の破損は対象読み取り・完全検証・展開で終了コード3になり、失敗した展開の出力は公開されなかった。

追加作業後のmacOS Rustテストは61件合格、個別起動用のHTTP TLS試験1件は対象外。fmt、Clippy、リリースビルドも合格した。キットZIPのSHA-256は `472744c9274663a0ceee2ba693b596ded7bdfd71e61238a61cc50ee2f2011735`。

## Web Readerの実ブラウザ検証

2026-12-08、macOS 26.6.2 arm64のChromium 153.0.8010.12で実施した。Browserプラグインが利用できない環境のためPlaywrightを使用した。画面とWasmの配信先は `http://127.0.0.1:8774/`。Windows 11 x64実機の返却アーカイブを選び、25項目の一覧、`dict-b.py` の位置7から29 Bの原本、完全検証を確認した。アーカイブ概要の `RAW / Zstd / 辞書付きZstdチャンク` は `21 / 1 / 2` と表示された。辞書なしのBasicでは従来どおり2種類を表示する。[画面の実装](../apps/web/app.js)

| ブラウザでの操作 | ファイルへの読み込み | うちDATA |
|---|---:|---:|
| Windows製アーカイブを開く | 2,997 B／4回 | 0 B |
| 固定ベクトルを開く | 751 B／4回 | 0 B |
| 固定ベクトルの一覧を取得 | 0 B | 0 B |
| 最初の辞書付きチャンクを読む | 4,125 B／2回 | 29 B |
| 次の辞書付きチャンクを読む | 29 B／1回 | 29 B |

辞書の破損時は、依存する原本の読み取りと完全検証が失敗し、画面にハッシュの不一致が出る。部分読み取り結果は非表示になり、読み込み量は失敗した操作の4,125 Bに更新された。構造検証、独立したRaw原本の読み取り、通常Basicの再オープンは成功した。

辞書圧縮のブラウザ試験7件と、8 GiBの疎アーカイブを含む既存Web Readerの回帰試験13件に合格した。1360×920と390×844の画面を確認し、狭い幅でも横方向にはみ出さなかった。ページで確認した通信はループバックへの静的資産取得のGETのみで、コンソール警告・例外は0件。Rustの標準テスト61件、fmt、Clippy、releaseビルド、Wasmのreleaseビルドも合格した。別起動用のHTTP TLS試験1件、Safari・Firefox、モバイル実機は今回の対象外。

## 証跡

各環境の検証結果と合成アーカイブ、チェックサムを保存した。ZIPのSHA-256は `a990fbab5df3c2247486d0abcac77c838d660f6208a12cc2d06b2d9e04b199bc`。

Windows実機の返却ZIPとmacOSの照合結果、APFSの展開時間を別の証跡ZIPに保存した。SHA-256は `1ac3165e209a90d1010976c93ff40609f465b9924daa7fa265a200150275ea5a`。

## 再実行

リポジトリのルートで実行する。検証用Pythonには `zstandard==0.25.0` と `blake3==1.0.10` が必要。辞書対応前のCLIを `OLD_AIARC` に設定する。

```sh
cargo build --release -p aiarc-cli --all-features --locked --offline
python3 tests/phase5/dictionary_vector.py
python3 tests/phase5/dictionary.py --cli target/release/aiarc \
  --legacy "$OLD_AIARC" --json target/dictionary-results.json
cargo test --locked --offline -p aiarc-core --test reader dictionary
```

展開時間の測定とWindows実機の再検証はそれぞれ次のコマンドで行う。Windowsでは生成したフォルダーごと固定ディスクにコピーし、`START-DICTIONARY.cmd` を起動する。Macに戻した結果ZIPのパスを `RETURNED_ZIP` に設定する。

```sh
python3 -m benchmarks.dictionary_extract --cli target/release/aiarc \
  --work target/phase5-dictionary-native/performance \
  --output target/dictionary-extract-results.json --filesystem APFS
python3 -B tests/phase5/windows_dictionary_package.py
python3 -B tests/phase5/windows_dictionary_return.py "$RETURNED_ZIP" \
  --json target/phase5-dictionary-native/verified.json
```

Web Readerの再検証は既存のWasmツールチェーンとPlaywrightを使う。配信コマンドを先に別ターミナルで起動する。Playwrightを直接解決できない場合は `PLAYWRIGHT_MODULE` にインストール済みの `index.mjs` のパスを、Chromiumを指定する場合は `WEB_READER_BROWSER` に実行ファイルのパスを設定する。[Web Readerのビルド要件](phase4-web-reader.md#ビルドと起動)

```sh
./script/build_web_reader.sh --offline
python3 -m http.server 8774 --bind 127.0.0.1 --directory target/phase4-web/dist
```

```sh
work="$(mktemp -d)"
python3 -B tests/phase5/web_dictionary_fixture.py "$work/fixtures"
node tests/phase5/web_dictionary.mjs http://127.0.0.1:8774/ "$work/fixtures" "$work/results"
```

オンライン配信向けの静的資産は `tar -czf target/phase4-web/web-reader.tar.gz -C target/phase4-web/dist .` でまとめられる。承認後、配信先へ展開し、Wasmを `application/wasm` で配信する。
