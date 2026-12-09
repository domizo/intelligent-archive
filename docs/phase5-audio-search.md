# Phase 5　音声内の発話検索の技術検証

アーカイブ内の英語の発話を語句で検索し、発話の時刻と原本への参照を返す `experiments/audio_search.py` を追加した。最新版のPython SDKを通じてCoreで原本を検証し、手元に保存済みのWhisper tinyをCPU int8で実行した。文字起こしの索引は実行中のメモリに置き、SQLite FTS5で検索する。[設計判断](adr/0022-local-speech-search.md)

## 実測結果

2026-12-08、macOS 26.6.2 arm64、CPython 3.11.11。既存のpipキャッシュとモデルだけで環境を作り、外部通信を禁止して実行した。faster-whisper 1.1.1、CTranslate2 4.6.0、SQLite 3.47.1を使用した。インストール済みのSamantha音声から英語6発話を生成し、WAV 3本に格納した。発話を置いた範囲はサンプル単位で記録し、2回の生成結果が全バイト一致した。[合成コーパス](../experiments/audio_search_corpus.py)・[実測JSON](../benchmarks/results/phase5-audio-search.json)

| 文字起こし方法 | 正しい原本・時刻区間が1位 | 上位3件に正しい区間 | 単語誤り率 |
|---|---:|---:|---:|
| ファイル全体を一度に処理 | 4/6 | 4/6 | 24.56%（14/57語） |
| 発話区間を検出して個別に処理 | 5/6 | 5/6 | 5.26%（3/57語） |

正解は、同じWAVの正解区間と検索結果の区間が重なることとした。最終版の正解5件は、結果区間の中央も正解区間内にあった。発話区間を分けたことで、初回に抜けていた `lighthouse` を検索できた。残る1件は `A dolphin` が `Adolphin` と認識され、`dolphin` に一致しなかった。この結果は合成音声に対する試作の実測で、時刻は発話区間の推定値である。

モデルの読み込み、WAV 3本の文字起こし、索引の構築まで1.52秒。索引を構築した後の検索は中央値0.015 ms、p95は0.098 msだった。原本4件（音声3本とテキスト対照1件）を独立したCLIで完全検証し、検索結果から音声3本の原本を全バイト照合した。検索前後のアーカイブのSHA-256は一致した。

## 入力制限と検証

- WAVは16 kHz、16 bit、モノラルPCM、1件4 MiB・60秒以内に限定する。アーカイブは256 MiB・8,192項目まで、音声候補は16件、候補の原本読み込みは合計32 MiBまで。1音声の発話検出は32区間、文字起こしは128区間まで。クエリは32件、1件512 UTF-8 B・32語まで。処理の節目で120秒の経過を確認する。
- 構造が壊れたアーカイブ、切断、空クエリと構文記号のみのクエリ、長さ・件数超過、モデル・トークナイザー欠落を拒否した。FTSの特殊構文を含む入力は、語句として扱うことを確認した。混在試料では破損WAV、容量・時間超過、無音を区別し、正常な候補を検索できた。
- 現行ソースで再ビルドしたPython SDKの既存試験19項目が合格した。Rustの既定61件と全feature 62件が合格し、各構成で個別起動用のHTTP TLS試験1件を除外した。fmt、Clippy、releaseビルドも合格した。

今回は英語発話の全文検索を評価した。日本語、環境音や音楽、実際の録音、発話の意味で探す検索は未評価。

## 再実行

SDKを[ビルド手順](phase4-python.md#ビルドと再検証)に沿って用意し、FTS5を含むPython環境へインストールする。検証で使ったパッケージの固定版、モデルとSilero資産のハッシュは証跡に保存した。コーパス生成にはmacOSの `say`、Samantha音声、`afconvert` を使う。既存のアーカイブを検索する試作では音声合成は不要。

```sh
audio_python=target/phase5-audio/env/clean-venv/bin/python
audio_model="$HOME/.cache/huggingface/hub/models--Systran--faster-whisper-tiny/snapshots/d90ca5fe260221311c53c58e660288d3deb8d356"
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' \
  "$audio_python" -B tests/phase5/audio_search.py target/release/aiarc \
  "$audio_model" --json target/phase5-audio-results.json
```

既存のアーカイブを検索する場合は `"$audio_python" -B experiments/audio_search.py ARCHIVE --model-dir "$audio_model" telescope` を使う。

合成アーカイブ、発話区間分割の前後の評価、SDK回帰、固定版とハッシュを保存した。証跡ZIPのSHA-256は `1ef2f824b9124f34df30c3b77520116c9737e74db9039e420f9ec6f11ea5a8a8`。
