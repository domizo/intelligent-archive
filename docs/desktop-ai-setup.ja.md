# Intelligent ArchiveをデスクトップAIに接続する

[English](desktop-ai-setup.md) · 日本語

Codex DesktopとClaude Desktopは、Intelligent Archiveの読み取り専用MCPでファイル一覧を取得し、UTF-8の本文を検索し、参照した原本のパスとバイト範囲を示せます。既存のBasic 0.1の `.aiarc` を、展開・変換・索引作成なしで使えます。索引のないBasicで本文を探すときは対象を絞ったリテラル検索、ファイル名を探すときはメタデータ検索を使います。[検索方法と制限](../spec/ai-access.md#決定的な検索と索引)

## AI連携のバージョン確認と更新

ビルド25以降の初期表示は英語です。**⌘＋,** で **Settings** を開き、**Language → 日本語** を選びます。選択した言語はその場で反映され、次回の起動時も使われます。以下のボタン名は日本語表示に合わせています。

ビルド24以降のローカルAI同梱版では、ツールバーのリンクアイコンを押すと連携画面が開きます。アーカイブを開く前から使えます。アイコンのツールチップと読み上げラベルは **AIと連携…** です。Codex DesktopまたはClaude Desktopのタブで **導入済み** と **同梱版** を比較できます。すでに導入してある場合は **更新があります** や **同梱版と同じバージョンです** の表示で状態を確認できます。

- **Codex Desktop** に **更新があります** と表示されたら、**添付用スキルを更新** を押します。アプリが配布した版と内容が一致する `SKILL.md` を更新します。独自に編集したスキルやシンボリックリンクは保持します。Codexの設定ファイル、同じフォルダー内の他のファイル、MCPの登録はそのまま使えます。Codexに変更が表示されない場合は再起動します。[Codexのスキル読み込み](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)
- **Claude Desktop** に **更新があります** と表示されたら、**Claude Desktopで更新…** を押し、Claude側の確認画面で承認します。拡張の識別子と **Archive (.aiarc)** の設定項目は継続して使用します。更新後はIntelligent Archiveに戻り、**再確認** で導入済みの版を確認します。[Claudeの拡張の導入と更新](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)

### 更新の検証

2026-12-09にこのMacでビルド24を起動した。初期画面のツールバーにはリンクのアイコンが表示され、アクセシビリティ上の名前は **AIと連携…** だった。各タブに導入済み `0.1.0`、同梱版 `0.1.1`、**更新があります** が表示された。

Codexで **添付用スキルを更新** を実行し、導入済みが `0.1.1` になって **同梱版と同じバージョンです** と表示された。導入した `SKILL.md` は同梱版と一致し、Codex Desktopの同梱app-serverから有効なスキル1件として検出された。既存のスキルフォルダーの識別子と、利用者のCodex設定ファイルのSHA-256は更新前後で一致した。

Claudeで **Claude Desktopで更新…** を押し、Claudeの更新確認画面でインストールを完了した。拡張 `0.1.1` は有効で、**Configure** に以前選択したアーカイブが設定されていた。Intelligent Archiveの **再確認** にも `0.1.1` と表示された。導入済みの拡張内のCLIは同梱版と一致し、Claudeの拡張設定とMCP設定のSHA-256は更新前後で一致した。

SwiftのCodex用テスト11件とClaude用テスト12件が合格した。Codexでは、旧版の更新、設定と隣接ファイルの保持、独自の編集・リンク・新しい版の保護、同時更新を一時ホームで確認した。Claudeでは未導入・旧版・同じ版・新しい版、不正なマニフェストとリンクの判定、確認処理前後の設定ファイルの一致を確認した。[Codexの試験](../tests/macos/CodexSkillInstallerChecks.swift)・[Claudeの試験](../tests/macos/ClaudeExtensionStatusChecks.swift)

署名を検証したビルド24を、このMacで普段使うIntelligent Archiveに配置した。Claudeの同梱拡張を使った回帰で `docs/a.txt` の原本 `[0, 6)` を照合した。macOSの読み取り専用7件、プレビュー描画8件、サムネイル7件と、システムのQuick Lookホストでの表示も合格した。

XcodeのReleaseビルド、Rustのフォーマット・Clippy・Releaseビルドが通った。Rust workspaceの既定85件と全機能87件のテストが合格し、各構成に既存の除外が1件あった。MCP対応CLIのReleaseビルドと、stdioを使った11ツール・27件の拒否結果の回帰試験も合格した。

## Codex Desktopで添付したアーカイブを読む

macOSのローカルAI同梱版でツールバーのリンクアイコンを押し、**Codex Desktop → 添付用スキルをインストール** を選びます。導入は初回だけで、同梱のスキルは現在のユーザーの `~/.agents/skills/intelligent-archive/SKILL.md` に追加されます。Codexで新しいローカルチャットを開き、スキルが表示されなければCodexを再起動します。[スキルの内容](../integrations/skills/intelligent-archive/SKILL.md)・[Codexのスキル検索先](https://learn.chatgpt.com/docs/build-skills)

### スキルを手動で追加する

インストーラーを同梱しないビルドの場合は、リポジトリのルートで次を実行してCodexのユーザースキルフォルダーに追加できます。この操作は初回のみです。

```sh
mkdir -p "$HOME/.agents/skills"
ln -s "$PWD/integrations/skills/intelligent-archive" "$HOME/.agents/skills/"
```

### チャットに添付する

スキルは、`~/Applications` または `/Applications` に置いたIntelligent ArchiveのローカルAI版に同梱される署名済みの `aiarc` や、別途導入した信頼できるローカルCLIを使えます。[CLIのビルド](usage.md#ビルドと最初のアーカイブ)

1. Codex Desktopで実行先を **このコンピュータ（This computer）** にし、入力欄に `.aiarc` を添付するかドロップします。ローカルプロジェクト内のファイルは `@` で参照できます。[Codexのファイル添付](https://learn.chatgpt.com/docs/changelog#codex-2026-02-05-app)・[ローカルチャット](https://learn.chatgpt.com/docs/environments/modes)
2. 何が入っているか、または探したい語句を質問します。スキルを明示するには `$intelligent-archive` と入力します。添付に `fixtures/basic-0.1.aiarc` を使った場合は「`docs/` の中から `hello` を探し、改行まで含めて読んだ原本のパスとバイト範囲を示して」と頼めます。期待する根拠は `docs/a.txt` の `[0, 6)` です。

Codexは、選ばれたローカルのアーカイブをCLIで直接開き、展開せずにメタデータと必要な範囲を読み取ります。次の質問では別の `.aiarc` を選べます。クラウドモデルを使う場合、読み取った抜粋がモデルに送られることがあります。

Claude Desktopの通常チャットで試した結果は [Claude Desktopでの直接添付](#claude-desktopでの直接添付) にあります。Claude Code Desktopのローカルセッションでは `@` でファイルを参照できます。Codeタブへの `.aiarc` の直接添付は未検証です。通常のChatGPTの公開対応形式一覧には `.aiarc` の記載がありません。[Claude Code Desktopのファイル参照](https://code.claude.com/docs/en/desktop#add-files-and-context-to-prompts)・[ChatGPTの添付形式](https://help.openai.com/en/articles/8555545-uploading-files-and-audio-to-chatgpt)

### アプリからのインストールの検証

2026-12-09にこのMacに署名済みのローカルAI同梱版ビルド23を配置した。アーカイブを開く前にツールバーの **AIと連携… → Codex Desktop → 添付用スキルをインストール** を実行し、初回に **インストールしました**、再実行時に **すでにインストールされています** と表示された。追加された `SKILL.md` のSHA-256は同梱データと同じ `89c6970fc2292ec97a0952c3c4b57c4767e4abfbed661710cca6503f12e43d02` だった。ディレクトリの権限は `0700`、ファイルは `0600` だった。同じ初期画面のClaude Desktop欄で拡張を開く操作と保存する操作が表示された。

このMacのCodex Desktopに同梱されたapp-serverで、アプリから追加したスキルが有効な状態で1件だけ検出された。署名を検証した `dev.domizo.intelligentarchive` のビルド23を `~/Applications/Intelligent Archive.app` に配置し、起動を確認した。

一時ホームを使ったSwiftのインストーラー試験6件が合格した。新規導入で入力データと一致し、再実行でファイルが置き換わらないことを確認した。内容が異なる既存スキルと保存先のリンクを保持し、別のユーザーが書き込めるディレクトリや不正なスキルデータを拒否した。12件同時に実行した場合は1件だけがファイルを確定し、残り11件は導入済みと判定した。[インストーラーの試験](../tests/macos/CodexSkillInstallerChecks.swift)

Rustのフォーマット、Clippy、workspaceとMCP対応CLIのReleaseビルドが合格した。workspaceのテストは既定85件・全機能87件が合格し、いずれも既存の除外が1件あった。MCPのstdio回帰で11ツールと27件の拒否結果を確認した。

既存Basicの `docs/a.txt` が一覧に表示される状態で、従来のMCP設定のコピーボタンと、そのBasicだけを許可する設定を確認した。macOSの回帰試験は読み取り専用7件、プレビュー描画8件、サムネイル7件に合格した。システムのQuick Lookホストから、ビルド23の拡張を使ったプレビューも確認した。

### 添付を起点とした読み取りの検証

このMacのCodex Desktopに付属するapp-serverで、ユーザー用に追加したIntelligent Archiveスキルを検出した。既存のBasic試料のコピーを対象に、書き込みと通信を禁止してローカルCLIを実行した。ファイル名に空白・非ASCII文字・引用符・セミコロンを含む状態で、`docs/a.txt` の検索一致 `[0, 5)` と、改行を含む原本 `[0, 6)`（`68 65 6c 6c 6f 0a`）を確認した。アーカイブのSHA-256は試験前後で一致した。

2026-12-09に、macOS 26.6.2（arm64）のCodex Desktop 26.1201.41126（33981）で `fixtures/basic-0.1.aiarc` をチャットに直接添付した。Codexがメッセージの添付から受け取ったローカルパスを、Intelligent Archiveビルド23の同梱CLI（`aiarc 0.1.0`）に渡した。メタデータで唯一のファイルを特定し、`docs/` に絞ったリテラル検索で6バイトを走査した。

チャットの回答に原本の内部パス `docs/a.txt`、`hello` の一致範囲 `[0, 5)`、改行を含む原本範囲 `[0, 6)` を示した。`read` が返した原本の6バイト（`68 65 6c 6c 6f 0a`）をメモリ内で照合した。CLIは書き込みと通信を禁止した状態で実行し、原本の展開や索引作成を行わず、アーカイブのSHA-256は読み取り前後で `1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf` と一致した。

## 開いているアーカイブの設定をコピー

1. macOSのIntelligent ArchiveでBasic 0.1の `.aiarc` を開きます。形式が0.1のPreviewやIntelligenceでも同じ操作ができます。
2. ツールバーのリンクアイコンから **Codex Desktop** を開きます。**開いているアーカイブをMCPで連携** を展開して対象のパスを確認し、**Codex用の設定をコピー** を押します。
3. Codex Desktopで**信頼済みのローカルプロジェクト**を開き、チャット欄に貼り付けます。プロンプトはそのプロジェクト内への登録と、開いた1件のアーカイブへの読み取り専用アクセスを指定します。登録が終わったら同じプロジェクト内で新しいローカルチャットを開き、`/mcp` で接続を確認します。
4. アーカイブ内の検索を依頼し、根拠となる内部パスと原本のバイト範囲を示すよう指定します。リポジトリの `fixtures/basic-0.1.aiarc` なら「`docs/` で `hello` を検索し、一致したファイルの原本を改行まで読み、内部パスと範囲を示してください」と依頼できます。期待する結果は `docs/a.txt` の `[0, 6)` です。

アプリは設定文をクリップボードにコピーします。設定文には対象の絶対パスが入り、MCP対応CLIを同梱するビルドではそのCLIを指定します。同梱していないビルドでは、信頼できるMCP対応の `aiarc` を使います。クラウドモデルを使うチャットに貼り付けると絶対パスが、検索時には取得した原本の内容がサービスに送られる場合があります。質問や内容をMac内で扱うには、アプリの **ローカルAI** を使います。[Codexのプロジェクト設定](https://learn.chatgpt.com/docs/extend/mcp?surface=app#connect-codex-to-an-mcp-server)・[ローカルAIの初回設定](macos-local-ai-setup.md)

### 検証記録

2026-12-09にApple Silicon Mac（macOS 26.6.2）でビルド21を作成した。固定試料 `fixtures/basic-0.1.aiarc` のSHA-256は `1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf`。CLIのリテラル検索で `docs/a.txt` の `hello` に一致する範囲は `[0, 5)`。原本の `[0, 6)` は `aiarc read fixtures/basic-0.1.aiarc --path docs/a.txt --offset 0 --length 6` で `68 65 6c 6c 6f 0a`（改行を含む `hello\n`）と照合した。

実機のIntelligent Archiveで、固定試料と同じSHA-256の試験用コピーを開いた。**AIと連携… → Codex用の設定をコピー** を押し、**コピーしました** の表示を確認した。クリップボードから取得したJSONには、ビルド21に同梱したMCP対応CLIと、開いた1件だけを許可する引数が含まれていた。設定先の指示はローカルプロジェクト内の `.codex/config.toml` だった。

コピーした設定を試験用プロジェクトで使い、このMacのCodex Desktopに同梱されたapp-serverからMCPを呼び出した。11ツールと許可済みアーカイブ1件を確認し、`search` が `docs/a.txt` の `[0, 5)` を返した。`read_text` と `read_range` の両方が原本の `[0, 6)` を返し、CLIで照合した6バイトと一致した。試験前後のアーカイブのSHA-256は同じだった。

Codex Desktop 26.1201.41126のローカルチャットに実際にコピーした設定文を渡し、一時プロジェクト内の `.codex/config.toml` が設定文と一致することを確認した。同じプロジェクト内で新しいチャットを開くと、Codexが `list_archives`、`search`、`read_text` を呼び出した。回答に `docs/a.txt`、原本範囲 `[0, 6)`、改行を含む `hello\n` が表示された。検索と原本照合にシェルは使われなかった。

既存のローカル推論コマンドも別に実行し、`hello`、`docs/a.txt`、`[0, 6)` を含む回答と構造化された根拠を取得した。[ローカル推論コマンド](codex-local-usage.md)

設定文のSwiftテストで、日本語・空白・引用符を含むパスのJSON往復、同梱CLIの有無、シンボリックリンクの解決、不正なパスの拒否を確認した。`/tmp` のようなパスの別名は、MCP側のシンボリックリンク拒否に合わせて実体パスへ解決した。Xcode Releaseビルド、Rustのフォーマット・Clippy・Releaseビルド、workspaceの既定85件・全機能87件のテストが合格した。各テストに既存の除外が1件ある。MCPのstdio回帰では11ツールと27件の拒否結果を確認した。Finder試料6件、Quick Lookのスナップショット48件、アプリモデル21件、システム側とのIPCの回帰試験にも合格した。

## Codexの設定プロンプトをコピー

Intelligent Archiveのリポジトリを **Codexのローカルプロジェクト**として開きます。次の文をCodexに貼り付けると、リポジトリ同梱の合成アーカイブで接続を試せます。

```text
docs/desktop-ai-setup.ja.md を読み、この信頼済みローカルプロジェクトに
Intelligent Archiveの読み取り専用MCPを設定してください。プロジェクト単位の
Codex設定を使い、既存の設定は保持してください。intelligent-archive-demo として
fixtures/basic-0.1.aiarc だけを許可し、CLIとアーカイブは絶対パスで指定してください。
再起動が必要なら、確認を再開する方法を案内してください。MCPのリテラル検索で
allow_scan を有効にし、docs/ 配下で hello を探してください。docs/a.txt の
改行を含む原本6バイトを読み、アーカイブ内パスとバイト範囲を
表示してください。ほかのアーカイブへのアクセスを許可する前に確認してください。
```

期待するパスは `docs/a.txt` です。`hello` の検索結果は `[0, 5)`、改行を含む原本 `hello\n` の範囲は `[0, 6)` です。範囲の終端は含みません。このサンプルでCodex app-serverと `codex exec` からのアクセスを検証済みです。[検証結果](ai-direct-access.md)

## 手動設定に使うMCPコマンドを用意する

RustとCコンパイラを用意し、リポジトリのルートで実行します。以下はmacOSのシェルの例です。

```sh
cargo build --release --locked --target-dir target/intelligence -p aiarc-cli --features mcp
printf '%s\n' "$PWD/target/intelligence/release/aiarc" "$PWD/fixtures/basic-0.1.aiarc"
```

次の設定例には、表示されたCLIとサンプルアーカイブの絶対パスを使います。Windowsの実行ファイル名は `aiarc.exe` です。[ビルドの前提](usage.md#ビルドと最初のアーカイブ)

## Codex Desktop

1. ChatGPTのデスクトップアプリで **Codex** を選び、ローカルのチャットを開きます。**設定 → MCP servers → Add server** で **STDIO** を指定します。
2. サーバー名を `intelligent-archive-demo` にし、コマンド欄に `aiarc` の絶対パスを入れます。引数は `mcp`、`serve`、`--allow-archive`、サンプルアーカイブの絶対パスの順に、4項目に分けて入力します。
3. 保存して案内に従って再起動します。チャットの `/mcp` で接続を確認し、`docs/a.txt` の原本を読み、パスとバイト範囲を示すよう依頼します。

設定画面から登録するとCodexの共通設定に追加されます。信頼済みのプロジェクトだけで利用するには、下の例を実際の絶対パスに置き換え、プロジェクトの `.codex/config.toml` に追加します。利用を終えるときは登録を無効にするか、追加した項目を削除します。[Codex公式のMCP設定](https://learn.chatgpt.com/docs/extend/mcp?surface=app#configure-in-the-chatgpt-desktop-app)

```toml
[mcp_servers.intelligent-archive-demo]
command = "/path/to/intelligent_archive/target/intelligence/release/aiarc"
args = ["mcp", "serve", "--allow-archive", "/path/to/intelligent_archive/fixtures/basic-0.1.aiarc"]
```

## Claude Desktopに拡張をインストールする

1. Apple Silicon MacのIntelligent Archiveでツールバーのリンクアイコンを押し、**Claude Desktop → Claude Desktopで開く** を選びます。アプリの初期画面からも操作できます。拡張はMCP対応CLIを含むビルドに同梱されます。ソースからビルドする場合は `./script/build_and_run.sh --build-local-ai` を使います。
2. Claude Desktopに表示されるパッケージを確認してインストールを承認します。設定画面から導入する場合は **Claude用の拡張を保存…** を押し、Claude Desktopの **Settings → Desktop app → ExtensionsのManage → Advanced settings → Install Extension…** で保存した `.mcpb` を選びます。旧レイアウトでは **Settings → Extensions** から進みます。[Claude Desktop公式手順](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)
3. 拡張設定の **Archive (.aiarc)** に、対象の `.aiarc` ファイルを1件選んで **Save** を押します。このボタンはClaude Desktopの設定を保存します。**Enable this connector** が表示されたらオンにします。Intelligent Archiveで対象を開いている場合は、**アーカイブのパスをコピー** を使い、ファイル選択パネルの **⌘⇧G** から貼り付けて移動できます。確認ダイアログが出ない場合は、Claude Desktopを前面に表示して **Save** を押してください。拡張は選んだファイルだけを読み取り専用で開きます。別のアーカイブを使うときはClaude Desktopで選び直します。
4. Claude Desktopのチャット入力欄にある **＋ → Connectors** でIntelligent Archiveを確認し、アーカイブ内の検索を依頼します。固定試料 `fixtures/basic-0.1.aiarc` なら「Intelligent Archiveで `docs/` の中から `hello` を検索し、一致した原本を末尾の改行まで読んで、アーカイブ内のパスと0始まり・終端を含まない原本のバイト範囲を示してください」と入力します。期待する回答は `docs/a.txt` の `[0, 6)` です。

利用を終えるときは、Claude Desktopの拡張管理でIntelligent Archiveを無効化します。Claude Desktopの設定でローカルの拡張を管理でき、チームの管理ポリシーによってはカスタム拡張が制限されます。Claudeのクラウドモデルには、検索や範囲読み取りで取得した内容が送られる場合があります。質問と本文をMac内だけで扱う場合は、Intelligent Archiveの **ローカルAI** を使います。[Claude Desktopの拡張](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)・[ローカルAIの初回設定](macos-local-ai-setup.md)

### Claude用拡張の検証記録

2026-12-09にApple Silicon Mac（macOS 26.6.2 / 25G83）でXcode Releaseビルド22を作成して配置した。インストール済みアプリの署名検証が合格した。アプリの実行ファイルのSHA-256は `71560b6dce2f12aace55d2ebfce6681cffcca1d3ca0c2ea66181547e12a01e16`、同梱 `.mcpb` は `bfa78fc58ff971bfdcde0fd2f8f1f43447e42bf8c5bf7a2cbc2ea3cfa26239a0` だった。

`.mcpb` 内のarm64実行ファイルの署名と実行権限を確認した。実行ファイルのSHA-256はアプリ同梱のMCP対応CLIと一致した。固定Basic試料のコピーを唯一の対象として拡張の起動引数を適用し、ファイル書き込みと通信を禁止した環境でMCPのstdio接続と読み取り専用ツール11件を確認した。`docs/a.txt` 内の `hello` は `[0, 5)` に一致し、原本の `[0, 6)` は改行を含む6バイト `68 65 6c 6c 6f 0a` だった。試料のSHA-256は前後とも `1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf` だった。

```sh
./script/build_and_run.sh --build-local-ai
python3 tests/macos/check_claude_extension.py "target/macos/local-ai/Intelligent Archive Local AI.app"
```

Rustのフォーマット、Clippy、Releaseビルド、MCP対応CLIのReleaseビルドが合格した。workspaceのテストは既定85件、全機能87件が合格し、各設定に既存の除外が1件あった。MCPのstdio回帰では11ツールと27件の拒否結果を確認した。既存のCodex設定文のSwift検証と、Quick Lookの読み取り専用7件、描画8件、システムサムネイル7件、ホストとのIPCも合格した。

実機のIntelligent Archiveで合成Basicを開き、**AIと連携… → Claude Desktop → Claude Desktopで開く** から拡張をClaude Desktop 18.19841.1へ渡した。インストール承認後にローカル拡張0.1.0が登録された。**Claude用の拡張を保存…** でも、既定の名前 `Intelligent Archive for Claude.mcpb` で保存できた。自動操作ではファイル選択時のネイティブ確認画面が開かなかったため、Claude Desktopを前面に表示し、**Archive (.aiarc)** の合成試料を手動で保存した。設定を開き直して選択したパスとコネクタが有効であることを確認した。

Claude DesktopのChatでフォルダを指定せずに新規チャットを開始した。ツール履歴にはIntelligent Archiveの `list_archives`、`search`、`read_text` の3件が表示された。`docs/` のリテラル検索で `hello` が `[0, 5)` に一致し、Claudeの回答に原本パス `docs/a.txt`、原本範囲 `[0, 6)`、末尾の改行を含む `hello\n` が表示された。原本は上記のCLI検証と一致した。

### Claude Desktopでの直接添付

2026-12-09に、macOS 26.6.2（arm64）のClaude Desktop 18.35363.2で通常のClaudeチャットを開き、**＋ → Add files → Upload from computer** で既存の合成Basic `fixtures/basic-0.1.aiarc`（417 B）を直接添付した。送信済みメッセージにも `.aiarc` の添付が表示された。質問には検索語 `hello` と回答の条件を指定し、原本パスや期待範囲は与えなかった。

Claude Opus 5.5は、添付アップロードをPythonのコード実行環境で読み、メモリ上で構造とハッシュを照合した。実行履歴にアップロード済みファイルへの読み取りと、原本・マニフェスト・インデックスのBLAKE3照合が記録された。この試験の回答には `docs/a.txt`、一致範囲 `[0, 5)`、改行を含む原本範囲 `[0, 6)` と `68 65 6c 6c 6f 0a` が表示された。範囲は原本内の0始まりで、末尾を含まない。回答に生成ファイルはなく、Intelligent ArchiveのMCP拡張を使ったツール呼び出しもなかった。

このMacの同梱CLIを、書き込みと通信を禁止して別途実行し、原本の6バイトをメモリ内で照合した。アーカイブのSHA-256は `1f08a350f309c9c933e2a3372549b81f524028ce6300a0ce7616c27971580caf` で一致した。

直接添付ではファイル全体がClaudeへアップロードされる。今回確認した原本DATAは非圧縮の小さな合成試料1件で、Claudeのコード実行による読み取りだった。公式の添付対応形式一覧に `.aiarc` は掲載されていない。[Claudeの添付形式](https://support.claude.com/en/articles/8241126-upload-files-to-claude)・[Claudeのコード実行環境](https://support.claude.com/en/articles/12111783-create-and-edit-files-with-claude)

### Claude Desktopの手動設定

**設定 → Developer → Edit Config** で、既存の登録を保持したまま `mcpServers` に下の項目を追加します。例のパスは先ほど表示した絶対パスに置き換えます。Claude Desktopを終了して開き直し、**＋ → Connectors** からサーバーを確認します。

```json
{
  "mcpServers": {
    "intelligent-archive-demo": {
      "command": "/path/to/intelligent_archive/target/intelligence/release/aiarc",
      "args": [
        "mcp",
        "serve",
        "--allow-archive",
        "/path/to/intelligent_archive/fixtures/basic-0.1.aiarc"
      ]
    }
  }
}
```

[ローカルMCPの設定](https://modelcontextprotocol.io/docs/develop/connect-local-servers)

## ChatGPTの通常チャットとデータの取り扱い

ChatGPTデスクトップアプリでローカルSTDIOに接続するときは **Codex** を選びます。通常のChatGPTでカスタムMCPを使う場合はリモートのエンドポイントまたはSecure MCP Tunnelを使います。文書を1件添付する場合は、PDFやプレーンテキストなどの対応形式を使います。[カスタムMCP接続](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)・[添付できる形式](https://help.openai.com/en/articles/8555545-uploading-files-and-audio-to-chatgpt)

デスクトップ版のChatGPT Workでは、ローカルMCPを同梱するプラグインも利用できます。Intelligent ArchiveのWork向けプラグインは今後の連携候補です。[デスクトップ専用プラグイン](https://developers.openai.com/plugins/deploy/desktop-only)・[ローカルのプラグイン一覧を使った試験](https://developers.openai.com/plugins/build/plugins#build-your-own-curated-plugin-list)

サーバーは `--allow-archive` で指定した各アーカイブの中身への読み取りを許可します。手元のBasicを使う場合は、指定するパスを変更してクライアントを再起動します。MCPがMacで動いていても、クラウドモデルを使うクライアントは取得した本文を送信することがあります。質問もアーカイブの内容もMac内で処理する場合は、Intelligent Archiveの **ローカルAI** を使います。[ローカルAIの初回設定](macos-local-ai-setup.md)

PDFのページプレビューはmacOSアプリ内で使えます。現行のMCPは原本バイト範囲とUTF-8テキストを扱い、PDF本文の抽出やOCRは対応範囲外です。[直接アクセスのツール](../spec/ai-access.md#apiとツール)・[PDFプレビュー](phase2.md#pdfのページ表示)
