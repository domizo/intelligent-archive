# Intelligent Archive 初回設定ガイド

## インストールしてアーカイブを開く

このアプリはApple Silicon搭載のMacで、macOS 14以降に対応しています。アーカイブの作成、プレビュー、展開はAIの設定なしで使えます。

1. DMGを開き、**Intelligent Archive** を **アプリケーション** フォルダにドラッグします。コピーが完了したら、アプリケーションフォルダから起動します。
2. 初回起動時の表示は英語です。日本語に切り替えるには **⌘,** で **Settings…** を開き、**Language** で **日本語** を選びます。英語に戻すには **⌘, → 言語 → English** を選びます。
3. **⌘O** または **アーカイブを開く…** で既存の `.aiarc` を開き、一覧から項目を選んでプレビューします。ファイルで試すには **新規アーカイブ…** を選び、プロファイルを **Basic** にして作成できます。Finderからプレビューするには、`.aiarc` を選んでスペースキーを押します。

アプリのMITライセンスはDMGの **LICENSE**、依存ライブラリのライセンスと著作権表示は **Third-Party Licenses** を開くと確認できます。インストール後は、Finderでアプリの「パッケージの内容を表示」を選び、`Contents/Resources` を開いてください。

## オプション：Codex Desktop・Claude Desktopと連携する

ツールバーの**リンクアイコン（AIと連携…）**は、アーカイブを開く前から使えます。連携にローカルモデルのダウンロードは不要です。読み取った内容がデスクトップアプリのクラウドモデルに送信される場合があります。質問と原本をMac内で扱うには、次の「ローカルAIを設定する」に進んでください。

### Codex Desktop

1. リンクアイコンから **Codex Desktop → 添付用スキルをインストール** を選びます。Codexでスキルが見つからなければCodexを起動し直します。[Codexのスキルの案内](https://learn.chatgpt.com/docs/build-skills)
2. Codexのローカルチャット（**This computer**）に既存のBasic `.aiarc` を添付します。必要に応じて `$intelligent-archive` を指定し、質問します。「`.txt` からこの用語を探し、原本のパスとバイト範囲を示してください」のように、探す語句と対象の種類を具体的に指定します。[Codexのローカル環境の案内](https://learn.chatgpt.com/docs/environments/modes)

### Claude Desktop

1. リンクアイコンから **Claude Desktop → Claude Desktopで開く** を選び、Claude側で **Install** を承認します。必要に応じて **Claude用の拡張を保存…** で `.mcpb` を保存し、Claude Desktopの拡張設定からインストールできます。[Claude Desktopの拡張インストール手順](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)
2. 拡張設定の **Archive (.aiarc)** で、読み取りを許可するBasicアーカイブを1件選択して **Save** を押します。チャットの **＋ → Connectors** で **Intelligent Archive** を確認し、原本のパスとバイト範囲を示すように質問します。対象を替えるときは拡張設定で選び直します。

### 連携を更新する

アプリの更新後、リンクアイコンから **導入済み** と **同梱版** を確認します。**更新があります** と表示された場合は **添付用スキルを更新** または **Claude Desktopで更新…** を選びます。Claude側では更新を承認し、Intelligent Archiveに戻って **再確認** を押します。

## オプション：ローカルAIを設定する

アプリの **ローカルAI** は、開いているBasicアーカイブの必要な範囲を読み取り、質問と回答をこのMac上で処理します。OpenAI APIキーは不要です。モデルと実行環境は別途用意します。

### 実行環境とモデルを用意する

1. Codex CLIを同梱したmacOS版の `ChatGPT.app` を `/Applications` または `~/Applications` に置きます。スタンドアロンのCodex CLIを使う場合、アプリは `/opt/homebrew/bin/codex` または `/usr/local/bin/codex` を参照します。[OpenAIの公式ダウンロード](https://chatgpt.com/download/)
2. Python 3.10以降と `llama-server` を用意します。Homebrewを使う場合、公式対応はmacOS 15以降です。アプリは `/opt/homebrew/bin` または `/usr/local/bin` から実行ファイルを見つけます。[Homebrewの対応環境](https://docs.brew.sh/Installation) · [llama.cppのFormula](https://formulae.brew.sh/formula/llama.cpp)

   ```sh
   brew install python3 llama.cpp
   /opt/homebrew/bin/python3 --version
   /opt/homebrew/bin/llama-server --version
   ```

3. LM Studioの **Discover** で `lmstudio-community/gpt-oss-20b-GGUF` を検索し、`gpt-oss-20b-MXFP4.gguf`（約12.1 GB）をダウンロードします。同じGGUFをすでに持っている場合はそのファイルを使えます。Intelligent Archiveがモデルを自動で起動します。[LM Studioのモデル取得手順](https://lmstudio.ai/docs/app/basics/download-model) · [対象GGUFの配布元](https://huggingface.co/lmstudio-community/gpt-oss-20b-GGUF/blob/main/gpt-oss-20b-MXFP4.gguf)

### 質問して原本を照合する

1. Basicアーカイブを開き、ツールバーの **ローカルAI** を押します。LM Studioの既定フォルダにモデルがない場合は **モデルを選択…** でGGUFを指定します。**既定に戻す** で既定の場所を使う設定に戻せます。
2. 探したい語句とフォルダ名または拡張子を入力し、**質問する** を押します。回答の下に参照した原本のパスとバイト範囲が表示されます。`[0, 6)` は先頭の6バイトを表し、終点のオフセット6を含みません。
3. 初回はモデルの読み込みを待ちます。中断するには **停止** を押すか、質問画面を閉じます。

実行環境やモデルの案内が表示された場合は、上のバージョン確認コマンド、`ChatGPT.app` の保存先、モデルのダウンロードが完了しているかを確認し、**設定を再確認** を押します。アプリが参照するモデルの既定パスは次のとおりです。

```text
~/.lmstudio/models/lmstudio-community/gpt-oss-20b-GGUF/gpt-oss-20b-MXFP4.gguf
```
