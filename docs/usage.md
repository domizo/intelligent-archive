# Intelligent Archive 利用ガイド

Intelligent Archiveのアプリ、CLI、MCP、Python SDKの操作方法と、アーカイブ形式ごとの扱いをまとめています。コマンド例は、特記がなければリポジトリのルートから実行します。[プロジェクト概要（日本語）](../README.ja.md)・[English README](../README.md)

- [アプリとFinder](#macosアプリとfinder)
- [ビルドと最初のアーカイブ](#ビルドと最初のアーカイブ)
- [AIと全文検索](#ai用コンテキスト全文検索mcp)
- [Python SDK](#python-sdk)
- [データを預ける前に](#データを預ける前に)
- [検証と設計資料](#検証と設計資料)

## macOSアプリとFinder

Apple Silicon Macで、XcodeとRustを用意して `./script/build_and_run.sh --build` を実行する。生成した `target/macos/DerivedData/Build/Products/Release/Intelligent Archive.app` をユーザーの「アプリケーション」に配置して一度起動する。Finderのプレビューとサムネイルにはこのアプリと同梱の2つのQuick Look拡張が必要。

Finderで `.aiarc` を選択してスペースを押すとQuick Lookが開き、一覧から画像・動画・テキストを選べる。ダブルクリックで開くアプリでは「パスを検索」でファイル名やフォルダー名を絞り込み、選んだ項目を展開せずにプレビューできる。テキストの先頭64 KiBまでを右側に表示する。Previewのある画像ではFinderのアイコンにも代表画像が表示される。[プレビューの対応形式](quick-look-media.md)・[署名と登録の手順](phase2.md#ビルド配置再検証)

ファイルを選び、右ペインのファイル名の横にある「プレビューのみ」を押すと、プレビューがウインドウに広がる。内容のプレビューに未対応のファイルでは名前とサイズ、拡張子があればその拡張子を表示する。←・→キーかツールバーの矢印ボタンで前後のファイル、↑・↓キーで先頭・末尾のファイルへ移動できる。フォルダーを飛ばし、検索中は検索結果の中でページをまたいで移動する。「一覧に戻る」かEscキーを押すと、最後に表示したファイルを選択した一覧に戻る。[アプリでの操作](phase2.md#アプリで検索とプレビュー)

PDFはアプリの右ペインと「プレビューのみ」で、展開せずに読める。前後のページボタンでPDF内を移動し、ページ番号と総ページ数を確認できる。[PDFの操作と制限](phase2.md#pdfのページ表示)

項目を取り出すには一覧で選択し、青色の「選択項目を展開」を押す。作成するにはファイルまたはフォルダをアプリにドロップし、BasicまたはPreview、圧縮レベル、新規出力の親フォルダと名前を選ぶ。

Finderでファイルやフォルダを選び、右クリックの「サービス」から `.aiarc に圧縮`（英語メニューでは `Compress to .aiarc`）を選べる。複数選択は1つのアーカイブにまとまる。同じフォルダ内の項目を選んだ場合は、作成時にそのフォルダが保存先の初期値になる。 [操作とサービスの有効化](phase5-finder-service.md)

## Windowsビューアー

Windows x64で `IntelligentArchive.exe` と `aiarc_ffi.dll` を同じフォルダーに置き、EXEを起動する。「開く…」（Ctrl+O）でローカルの `.aiarc` を選ぶと、ファイル一覧が表示される。パスで一覧を絞り込み、行を選ぶと、アーカイブに格納されたテキスト抜粋または画像サムネイルをアプリ内で確認できる。読み取り専用で、アーカイブの作成と展開にはWindows版CLIを使う。[ビルド手順と実機での検証](phase4-windows-viewer.md)

## Web Reader

ローカルの `.aiarc` をブラウザで開き、一覧、指定バイト範囲、整合性を確認するWasm検証版。ファイルはブラウザで処理し、RustのReaderとZstandardデコーダーを使用する。[起動方法とブラウザでの検証](phase4-web-reader.md)

## Lance連携

ローカル検証ツールでPNG・JPEGとUTF-8テキストの原本、セグメント、格納済みEmbedding、原本のバイト範囲をLanceに書き出し、そこから新しい `.aiarc` を作成できる。[入出力コマンドと原本照合結果](phase4-lance.md)

## AI用コンテキスト・全文検索・MCP

### 手元のBasicをAIから読む

既存の `.aiarc` をそのまま指定できる。AIホストは最初に `get_bootstrap` で能力を確認し、必要な一覧・検索・テキスト・バイト範囲だけを取得する。通常のCoreとCLIにはモデルやMCPランタイムが不要。以下はプロジェクトルートで実行する例。

```sh
cargo build --release --locked -p aiarc-cli --features mcp
aiarc_bin="$PWD/target/release/aiarc"
archive="$PWD/fixtures/basic-0.1.aiarc"
"$aiarc_bin" context bootstrap "$archive" --json
"$aiarc_bin" search "$archive" hello --mode literal --prefix docs --allow-scan --json
"$aiarc_bin" read "$archive" --path docs/a.txt --offset 0 --length 5
```

Codexで使う場合は、次のようにローカルstdioサーバーを登録する。起動時に許可したアーカイブ全体をAIホストが参照できる。クラウドモデルを選んだホストは取得した内容を外部へ送信し得るため、ローカル限定の情報にはローカル推論を選ぶ。例に使う固定ベクトルの本文は合成データの `hello\n`。[CodexのMCP設定](https://developers.openai.com/codex/mcp/)

```sh
codex mcp add intelligent-archive -- "$aiarc_bin" mcp serve --allow-archive "$archive"
codex mcp get intelligent-archive
# 利用を終了して登録を解除するとき
codex mcp remove intelligent-archive
```

macOSアプリでは **AIと連携…** から、開いているBasicのCodex Desktop用プロンプトをコピーできる。[アーカイブを開いて設定をコピーする手順](desktop-ai-setup.ja.md#開いているアーカイブの設定をコピー)

macOSアプリのローカルAIでは、開いているBasicにツールバーから質問できる。ターミナルから使う場合は `python3 script/local_codex.py <Basicアーカイブ> <質問>` で推論と中継を起動できる。[DMGでの初回設定](macos-local-ai-setup.md)・[ローカルビルドの操作手順](macos-local-ai.md)・[CLIの起動・停止手順](codex-local-usage.md)

繰り返し全文検索する場合は、対象を選んでローカル索引を作る。索引には選択したUTF-8原本の本文が含まれるため、保存先には自分専用の新規ディレクトリを使う。アーカイブ更新後は同じ手順で新しい名前の索引を作成する。索引は不要になった時点でそのファイルだけを削除できる。

```sh
cache_dir="$(mktemp -d)"
cache_dir="$(cd "$cache_dir" && pwd -P)"
"$aiarc_bin" index "$archive" --include docs/a.txt --index-path "$cache_dir/search.iaidx"
"$aiarc_bin" search "$archive" hello --mode fulltext --index-path "$cache_dir/search.iaidx" --json
# 索引付きサーバーを手動起動する例（Codex登録時にも同じ引数を使える）
"$aiarc_bin" mcp serve --allow-archive "$archive" --index-path "$cache_dir/search.iaidx"
```

`auto` は索引のないBasicでは属性を検索する。原本の部分一致には `literal`、`allow_scan` と対象パスまたは拡張子を指定する。検索結果の `scope_coverage` は検索できた範囲を示す。原本の根拠には `path`、`source_digest`、`locator.start` と `locator.end`（終端を含まない）を使用する。[API・制限](../spec/ai-access.md)・[検証と性能](ai-direct-access.md)

### 索引を内蔵したアーカイブを作る

本文検索と根拠の取得はIntelligence構成のCLIとMCPから使える。既存のBasicまたはPreviewを入力に、明示的に選んだファイルだけを索引化する。保存先には新しいファイル名を指定する。英語にはFTS5の単語検索、日本語にはtrigram、3文字未満の日本語には部分一致を使う。要約とローカルEmbeddingは個別に有効化できる。UTF-8テキスト・Markdown・JSON・ソースコードに対応する。

```sh
cargo build --locked --release --target-dir target/intelligence -p aiarc-cli --features mcp
aiarc="$PWD/target/intelligence/release/aiarc"
work="$(mktemp -d)"
work="$(cd "$work" && pwd -P)"
"$aiarc" index fixtures/basic-0.1.aiarc --include docs --summaries --output "$work/notes.aiarc" --json
"$aiarc" search "$work/notes.aiarc" hello --mode fulltext --json
"$aiarc" read "$work/notes.aiarc" --path docs/a.txt --offset 0 --length 6
"$aiarc" models --json
```

検索結果には原本パス、BLAKE3、セグメント、原本のUTF-8バイト位置、派生情報かどうか、実行経路と対象範囲を含む。モデルを使う場合は索引作成と検索に同じ `--model` を指定する。例は `--model apple-word-en` と `--mode semantic` または `--mode hybrid`。MCPは起動時に指定したアーカイブだけをstdioで読み取る。

```sh
codex mcp add intelligent-archive -- "$aiarc" mcp serve --allow-archive "$work/notes.aiarc"
codex mcp get intelligent-archive
codex mcp remove intelligent-archive
```

上記のCodexコマンドは実行したユーザーの登録を変更する。隔離した一時設定での登録・解除と、Codexクライアントによる「一覧→検索→原本範囲」の検証手順を掲載した。[MCPの設定・検証](phase3-mcp.md)・[Phase 3の検証結果](phase3.md)

## Python SDK

ローカルのアーカイブをPythonから読み取り、全文検索の結果を原本と照合できる。ビルド済みwheelを仮想環境にインストールした後、リポジトリのルートで次の例を実行できる。[インストール・ビルド・検証記録](phase4-python.md)

```python
import intelligent_archive as ia

with ia.open("fixtures/intelligence-1.aiarc") as archive:
    hit = archive.search("hello", mode="fulltext", top_k=1)["results"][0]
    span = hit["locator"]
    original = archive.read_range(hit["path"], span["start"], span["end"] - span["start"])
    assert original == b"hello\n"
```

`list` はページと次のカーソルを、`read` と `read_range` は `bytes` を返す。`read` は1ファイル最大16 MiB。大きなファイルは `read_range` で分割して読み、アーカイブ全体の整合性を確認するには `verify(full=True)` を使う。

## HTTP Rangeでの一覧・部分読み込み・検索

CLIの `remote` 機能で、強いETagとRangeに対応するHTTPS上の静的アーカイブを開ける。本文検索を使うときは `intelligence` も有効にする。以下はプロジェクトのルートで実行し、`ARCHIVE_URL` には利用を許可されたオブジェクトのURLを設定する。

```sh
cargo build --locked --release --target-dir target/phase4 -p aiarc-cli --features remote,intelligence
aiarc="$PWD/target/phase4/release/aiarc"
"$aiarc" remote list "$ARCHIVE_URL" --limit 10 --json
"$aiarc" remote read "$ARCHIVE_URL" --path docs/ja.md --offset 0 --length 9
"$aiarc" remote search "$ARCHIVE_URL" '鉱石の' --mode fulltext --json
```

`remote` の後、操作名の前に `--allow-host HOST`、`--max-transfer-bytes N`、`--max-requests N` を指定できる。`--stats 新規ファイル.json` は要求回数、本文の転送量、キャッシュのヒット数などを記録する。オブジェクトの変更や応答範囲の不一致で処理を停止する。ファイル全体を標準出力へストリームする場合は終了コードまで確認する。手元で試す場合は、合成アーカイブとループバックサーバーを自動生成する検証スクリプトを利用できる。[実行例と検証結果](phase4.md)

## 配布済みCLIを使う

`v0.2.2`は、LinuxとWindows向けのCLI配布版です。実行ファイルは`aiarc 0.1.0`と表示します。各パッケージにMITライセンスと依存ライブラリのライセンス表示を収録しています。空の作業フォルダーで対象OSの手順を実行します。CLIを起動する前に、配布されたSHA-256の一覧とパッケージを照合します。[リリースとチェックサム](https://github.com/domizo/intelligent-archive/releases/tag/v0.2.2)・[Basicサンプル](../fixtures/basic-0.1.aiarc)

### Linux x86_64

glibc 2.34以降が必要です。`curl`、`tar`、`sha256sum`が使えるシェルで実行します。

```sh
(
  set -e
  release='https://github.com/domizo/intelligent-archive/releases/download/v0.2.2'
  bundle='aiarc-v0.2.2-linux-x86_64.tar.gz'
  curl --proto '=https' --proto-redir '=https' -fLO "$release/$bundle"
  curl --proto '=https' --proto-redir '=https' -fLO "$release/SHA256SUMS"
  awk -v bundle="$bundle" '$2 == bundle { print }' SHA256SUMS | sha256sum --check -
  tar -xzf "$bundle"
  cd "${bundle%.tar.gz}"
  curl --proto '=https' --proto-redir '=https' -fLO https://raw.githubusercontent.com/domizo/intelligent-archive/18d9439b89eab060756c584f11e5cea08432f6f0/fixtures/basic-0.1.aiarc
  ./aiarc --version
  ./aiarc list basic-0.1.aiarc
  ./aiarc verify basic-0.1.aiarc --full
  ./aiarc extract basic-0.1.aiarc --output restored
)
```

### Windows x64

PowerShellで実行します。実行ファイルは未署名のため、WindowsでSmartScreenの警告が表示されることがあります。

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $release = 'https://github.com/domizo/intelligent-archive/releases/download/v0.2.2'
    $bundle = 'aiarc-v0.2.2-windows-x86_64.zip'
    Invoke-WebRequest -UseBasicParsing -Uri "$release/$bundle" -OutFile $bundle
    Invoke-WebRequest -UseBasicParsing -Uri "$release/SHA256SUMS" -OutFile SHA256SUMS
    $pattern = '^([0-9a-fA-F]{64})\s+' + [regex]::Escape($bundle) + '$'
    $checksum = @(Select-String -LiteralPath SHA256SUMS -Pattern $pattern)
    if ($checksum.Count -ne 1 -or
        (Get-FileHash -LiteralPath $bundle -Algorithm SHA256).Hash -ne $checksum[0].Matches[0].Groups[1].Value) {
        throw 'The package SHA-256 did not match SHA256SUMS.'
    }
    Expand-Archive -LiteralPath $bundle -DestinationPath .
    Push-Location ($bundle -replace '\.zip$', '')
    try {
        Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/domizo/intelligent-archive/18d9439b89eab060756c584f11e5cea08432f6f0/fixtures/basic-0.1.aiarc' -OutFile basic-0.1.aiarc
        .\aiarc.exe --version
        if ($LASTEXITCODE -ne 0) { throw 'CLI startup failed.' }
        .\aiarc.exe list basic-0.1.aiarc
        if ($LASTEXITCODE -ne 0) { throw 'Archive listing failed.' }
        .\aiarc.exe verify basic-0.1.aiarc --full
        if ($LASTEXITCODE -ne 0) { throw 'Archive verification failed.' }
        .\aiarc.exe extract basic-0.1.aiarc --output restored
        if ($LASTEXITCODE -ne 0) { throw 'Archive extraction failed.' }
    } finally {
        Pop-Location
    }
}
```

どちらの手順でも`docs/a.txt`を一覧表示し、サンプルを完全検証したうえで、`restored/docs/a.txt`に復元します。

## ビルドと最初のアーカイブ

Rust 1.100.1とCコンパイラを使う。macOSではXcode Command Line Tools、LinuxではCツールチェーン、Windows MSVCではVisual Studio Build ToolsのC++ワークロードが必要。通常のrustup環境では `rust-toolchain.toml` がツールチェーンを選択する。この作業ディレクトリで用意した専用環境を使う場合は、ルートで一度 `source .local-ia/env` を実行する。

以下はリポジトリのルートから実行できるPOSIXシェルの例。新しい作業場所を使うため、繰り返して試せる。

```sh
cargo build --workspace --release --locked
aiarc="$(pwd -P)/target/release/aiarc"
work="$(mktemp -d)"
cd "$work" && cd "$(pwd -P)"
mkdir -p source/docs source/empty
printf 'hello archive\n' > source/docs/note.txt

"$aiarc" pack source --output sample.aiarc --compression balanced
"$aiarc" inspect sample.aiarc --json
"$aiarc" list sample.aiarc --prefix docs/ --limit 100 --json
"$aiarc" read sample.aiarc --path docs/note.txt --offset 0 --length 5 > excerpt.bin
"$aiarc" verify sample.aiarc --structure
"$aiarc" verify sample.aiarc --full --json
"$aiarc" extract sample.aiarc --path docs/note.txt --output selected
"$aiarc" extract sample.aiarc --output restored
cmp source/docs/note.txt restored/docs/note.txt
```

Windowsビルドの実行ファイルは `target\release\aiarc.exe`。バイナリの部分取得ではバイト列を保持するシェルのリダイレクトを使う。

## 小ファイル用のZstandard辞書

類似した小ファイル向けに、学習済み辞書を `pack --dictionary` で指定できる。次の例はZstandard CLIで別のファイル集合から辞書を作り、アーカイブを作成する。

```sh
zstd --train --maxdict=4096 training/*.txt -o corpus.zdict
aiarc pack source --dictionary corpus.zdict --output sample-dict.aiarc
aiarc verify sample-dict.aiarc --full
```

4 KiB以下のチャンクで通常の格納方法より小さくなるときだけ辞書圧縮を使う。圧縮に使われた辞書はアーカイブに入るため、読み取り時に辞書ファイルは不要。辞書には学習素材の断片が残り得るため、共有先に開示できるデータで学習する。容量は辞書を含むアーカイブ全体で比較する。旧版CLIとの交換やSnapshot 0.2への取り込みが必要な場合は、`--dictionary` を省略して作成する。[検証と容量比較](phase5-dictionary.md)

## 増分更新とスナップショット

現在のファイル集合をBasic 0.1で用意し、ローカルのSnapshot 0.2履歴へ取り込む。`snapshot update` は直前の世代から再利用できるチャンクを参照し、新しいチャンクだけを書き足す。通常の `list`、`read`、`extract` は最新の確定世代を開く。`snapshot export` は指定した世代を旧版でも開けるBasic 0.1として新規作成する。[手順と検証結果](phase5-snapshots.md)

```sh
aiarc snapshot create initial.aiarc --output history.aiarc
aiarc snapshot update history.aiarc changed.aiarc
aiarc snapshot list history.aiarc --json
aiarc snapshot export history.aiarc --generation 1 --output first.aiarc
aiarc snapshot compact history.aiarc --keep-last 1 --output compacted.aiarc --json
```

削除したファイルは過去世代に残る。履歴を開いたときに未完了の追記が報告された場合は、`aiarc snapshot recover history.aiarc` で直前の確定世代の末尾まで戻せる。

`snapshot compact` は指定した最新世代を新しい0.2履歴にまとめる。出力の世代番号は1から始まり、対応表が返る。元履歴は別ファイルとして保持される。[コンパクションの検証結果](phase5-compaction.md)

## 暗号化・分離署名

現行CLIの `protect encrypt` は、完全な0.1または0.2をパスフレーズで保護した0.3へ格納する。`protect list`、`read`、`extract`、`verify` は暗号化したまま開く。`signature sign` でアーカイブ全体の分離署名を作成でき、受領者は別経路で確認した公開鍵を指定して検証する。[操作と鍵管理](phase5-protection.md)・[0.3形式](../spec/format-0.3.md)

既定の `protection` 機能に `--features intelligence` を追加してビルドすると、`aiarc protect search` で暗号化した検索索引を使える。検索には認証済みの読み取りを使い、平文アーカイブのファイル作成は不要。[保護されたアーカイブの検索と操作](phase5-protection.md)

## Linuxの読み取り専用マウント

実験コマンド `aiarc-mount` は、LinuxのFUSE経由でBasic 0.1を一覧・読み取りできるようにする。辞書付きBasicも扱う。[対応環境・操作手順・検証結果](phase5-mount.md)

## ZIPとの双方向変換

`experiments/zip_exchange.py` でZIPとBasic 0.1を相互変換できる。macOSとLinuxでパスと原本を照合した。[対応範囲と再実行手順](phase5-zip-exchange.md)

## ローカル差分同期

`aiarc sync` はBasicまたはSnapshotの指定世代をローカルストアに送る。更新では格納済みのチャンクを再利用し、明示したHEADが一致するときに確定する。現在または過去の確定リビジョンを単一のBasic 0.1へ復元できる。[コマンド例と検証結果](phase5-delta-sync.md)

`aiarc sync compact STORE --output NEW_STORE` は、確定した全履歴を検証して新しいストアへコピーする。中断などで参照されなくなったオブジェクトを除外し、従来のマニフェストで過去版を取得できる。[ストア整理と検証結果](phase5-sync-compaction.md)

S3互換の差分同期はローカルのエミュレーターとCloudflare R2の専用非公開バケットで検証した。条件付き更新、コミット中断と再試行、単一Basicへの復元を確認した。[S3ループバック検証](phase5-s3-sync.md)・[R2実サービス検証](phase5-r2-sync.md)

## コマンド契約

| コマンド | 入出力 |
|---|---|
| pack | 入力はディレクトリ1個。ルート自身を除いた相対パスを格納する。出力は入力ツリー外の未存在のファイル名。fast / balanced / high はZstdレベル1 / 3 / 15。`--dictionary` は4 KiB以下の学習済みZstandard辞書。 |
| inspect | サイズはbytes。flags、件数、codec別チャンク数、未知任意セクション、警告を表示する。辞書圧縮が使われた場合は `has_zstd_dictionary` と `zstd_dictionary_chunks` をJSONに追加する。size_fraction は格納長÷論理長、compression_ratio はその逆数、saving は 1 − size_fraction。論理長0ではすべてnull。 |
| list | 正規パスの要素境界でprefixを絞る。ディレクトリ自身も含む。UTF-8バイト順で既定100・最大1000件。`--after` に直前ページのnext_cursorを渡す。終端はnull。人間向け一覧は不可視・双方向制御文字をエスケープする。正確なパスとカーソルはJSONで取得する。 |
| read | offsetとlengthはセット。両方省略すると全ファイルを順にstdoutへ書き出し、最後に原本ハッシュを確認する。範囲は最大16 MiB、EOFで長さ0も有効。範囲取得が検証するのは対象チャンク。失敗時、すでにstdoutに書いたバイトは取り消せない。 |
| extract | `--path` は反復可能。ディレクトリを指定すると子孫も対象。出力は未存在のディレクトリ名。選択全体を検証してから公開する。 |
| verify | 既定はstructure。Header・Footer・Directory・METADATAを検査する。fullは原本・チャンク・使用した辞書・未知任意セクションの格納ハッシュも検証する。 |

`read` のstdoutには原本のバイトだけを書く。ほかのコマンドで `--json` を指定すると成功時はstdoutにJSONオブジェクト1件、失敗時はstderrに `{"schema_version":1,"error":{"code":3,"message":"..."}}` の形で診断を返す。メッセージ文言は機械判定に使わずcodeを使う。成功時の共通項目は `schema_version: 1`。packは `packed`、extractは `extracted` と `warnings`、verifyは `verified`、listは `entries` と `next_cursor` を持つ。listの通常ファイルの `content_digest` はBLAKE3小文字hex、ディレクトリではnull。

| 終了コード | 意味 |
|---|---|
| 0 | 成功 |
| 1 | その他（予約） |
| 2 | CLIの引数不正 |
| 3 | 破損、不正な構造、整合性不一致 |
| 4 | 未対応の形式・機能 |
| 5 | I/O・権限・見つからない読み取り対象 |
| 6 | サイズ・件数・メモリ・時間等の制限 |
| 7 | 出力衝突、パス、範囲外、入力変更などのポリシー拒否 |

## データを預ける前に

保存対象は通常ファイルのバイト列、portable UTF-8パス、空ディレクトリ。取得できたmode・mtimeを記録し、展開先で安全に反映できる範囲を復元する。属性の丸めや権限制限は警告として報告する。ACL、xattr、ADS、所有者、ハードリンク構造、sparse属性は対象外。`pack` はBasic 0.1を作る。暗号化と署名は専用コマンドで追加する。

出力の親には自分が管理する既存ディレクトリを選ぶ。入力ルートと出力親の途中にもシンボリックリンクを含めない。macOSの `/tmp` や `/var` を使用する場合は、確認済みの作業場所で `pwd -P` により物理パスを取得できる。Windowsでは他ユーザーへアクセス権を継承しない親を使う。アーカイブ・元データを同時に編集するプロセスがある場合、厳密なスナップショットにはファイルシステム側の機能が必要。

## 検証と設計資料

Windows・Linux向けの配布候補は、現物のZIP・tar.gzを使ってローカルや手動のGitHub Actionsで検査できます。[CLI配布物の検証手順（英語）](cli-package-check.md)

### 公開ドキュメントのリンク検査

[Documentation linksワークフロー](../.github/workflows/documentation-links.yml)は、pushとプルリクエストのたびに日英のREADMEからリンクをたどり、Git管理下のファイル、見出し、旧非公開リポジトリへの参照を検査する。公開リポジトリへのpush、週次の定期実行、手動実行では、公開リリースノートと外部のリンク先も検査する。掲載元がブラウザでの確認を求める場合は、そのリンクをログに記録する。

Python 3.10以降を使い、リポジトリ内のリンク検査とそのテストを再実行できる。

```sh
python3 -m venv target/doc-links
target/doc-links/bin/python -m pip install --require-hashes --only-binary=:all: -r tests/doc-links-requirements.txt
target/doc-links/bin/python -B tests/doc_links.py
target/doc-links/bin/python -B script/check_doc_links.py
```

### ビルド・テスト・監査

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
cargo test --workspace --no-default-features --locked
cargo build --workspace --release --locked
cargo install --locked cargo-audit@0.23.0 cargo-deny@0.22.3 cargo-fuzz@0.13.2
cargo deny check
cargo audit --deny warnings
rustup toolchain install nightly --profile minimal
mkdir -p fuzz/corpus/parse_archive
cp fixtures/basic-0.1.aiarc fuzz/corpus/parse_archive/golden
cp fuzz/seeds/* fuzz/corpus/parse_archive/
cargo +nightly fuzz run parse_archive -- -max_total_time=60 -max_len=16384 -rss_limit_mb=1024
```

- [開発仕様書](../DEVELOPMENT_SPEC.md)と[バイト形式の正本・固定ベクトル](../spec/format-0.1.md)
- [アーキテクチャ](architecture.md)と[設計判断](adr/)
- [Phase 0検証報告](phase0.md)・[Phase 1実装・検証報告](phase1.md)
- [進捗・ゲート判定](status.md)、[テスト結果](verification.md)、[安全性・依存監査](security.md)
- [ネイティブWindows・NTFSでの検証手順](windows-native.md)と[アーカイブ交換の実績](windows.md)
- [macOS・Linux・WindowsでCore CIを実行した記録と再現手順](r06.md)
- [性能比較の実測値](benchmarks.md)・[ベンチマークの再実行方法](../benchmarks/README.md)
