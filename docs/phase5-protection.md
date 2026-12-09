# Phase 5　暗号化・分離署名

仕様書§12.2のローカルCLI。0.3エンベロープはBasic、Preview、Intelligenceの0.1と、全世代が確定したSnapshot 0.2をそのまま格納する。内側のファイル名、原本、チャンクダイジェスト、索引、プレビュー、世代情報を暗号化する。一覧・選択展開・範囲読み取りには復号した `ReadAt` を使う。[形式仕様](../spec/format-0.3.md)・[ADR 0017](adr/0017-archive-protection.md)

## 操作

```sh
aiarc protect encrypt history.aiarc --output sealed.aiarc
aiarc protect list sealed.aiarc --json
aiarc protect verify sealed.aiarc --full
aiarc protect decrypt sealed.aiarc --output restored.aiarc

aiarc signature keygen --output signer.aiarc-key
aiarc signature public-key signer.aiarc-key --output signer.pub
aiarc signature sign sealed.aiarc --key signer.aiarc-key --output sealed.sig
aiarc signature verify sealed.aiarc --signature sealed.sig --public-key trusted-signer.pub
```

通常は端末の非表示入力を使う。作成時は同じパスフレーズを2回入力する。自動処理で必要な場合にだけ `--passphrase-stdin` に1行を渡してEOFで閉じる。実用のパスフレーズは十分な長さと乱数性を持たせ、CLI引数・環境変数・シェルの履歴・ログには入れない。受領者は別の信頼できる経路で公開鍵のSHA-256指紋を確認し、他の利用者が書き換えられないファイルを `--public-key` に指定する。

`protect list`、`read`、`search`、`extract` は履歴の最新確定世代を対象とする。他の世代を扱うときは `protect decrypt` で元の0.2を復元して `snapshot export` を使う。`protect read` の全ファイルモードは通常の `read` と同じストリーム出力で、途中で失敗した場合は終了状態を確認して出力を破棄する。`protect extract` は認証と原本検証を終えた新規ディレクトリーを公開する。GUI、SDK、Webへ渡すときは従来形式へ明示的に復号する。

`protect decrypt` は、OSが一時ファイルを管理できる出力先で、完全検証したアーカイブを新しい名前へ公開する。必要なファイルシステム操作を使えない出力先ではエラーになる。[復号時の一時平文対策](phase5-decrypt-mitigation.md)

## 暗号化アーカイブの検索

`protection` はCLIの既定機能。そこに `intelligence` を有効にすると、格納済みの索引を認証付きで読み、SQLiteをメモリ上で処理できる。平文アーカイブは作成せず、検索結果は標準出力へ返す。索引を含めるには、`index` でIntelligence 0.1を作成してから `protect encrypt` する。

```sh
cargo build --locked --release -p aiarc-cli --features intelligence
target/release/aiarc protect search sealed.aiarc '鉱石の' --mode fulltext --json
```

結果の `locator.start` と `locator.end` から範囲を求め、`protect read` に `--path`、`--offset`、`--length` を渡すと原本の該当範囲を取れる。認証に失敗した場合は終了コード3で停止する。検索は参照した範囲を認証し、アーカイブ全体の検証は `protect verify --full` で行う。[ADR 0033](adr/0033-protected-search.md)・[Phase 5完了時の統合試験](phase5-closeout.md)

## 鍵と公開範囲

分離署名は暗号化前後どちらのアーカイブにも使用できる。機密データは暗号化したファイルを署名対象とする。`signature verify` は指定した公開鍵で外側のバイト列を照合し、`protect verify --full` はパスフレーズで復号して全ブロック・原本・履歴を検証する。署名済みの古いファイルも有効な署名を持てるため、配布者が承認した版は信頼した配布経路で照合する。

秘密seedは別用途の0.3ファイルに暗号化して保存する。紛失に備える場合は保護されたバックアップとパスフレーズを別々に管理する。鍵を退役させるときは信頼済みの公開鍵一覧から除外し、失効の扱いを受領者と共有する。パスフレーズを失った鍵・アーカイブを復旧する手段はない。復号と展開の出力先には、本人が管理し共有・同期の対象になっていないローカルディレクトリーを選ぶ。Windowsの新規ファイルは親ディレクトリーのACLを継承する。出力先の復号ファイル、バックアップ、スナップショット、旧ビルドの強制終了時に残り得る `.aiarc-protection-*` はストレージ側で管理する。ファイル除去はストレージ上の全コピーの消去を保証しない。

外側には形式、用途、暗号スイートと正確な元アーカイブ長が見える。KDF用メモリ、派生鍵、Coreの復号ブロック用バッファを使用後にゼロ化する。OSキャッシュ、Readerが利用する原本・索引、内部の一時的なコピーの消去までは保証しない。大きな履歴の完全検証は全世代と原本を読み、実行時間はデータ量と世代数に依存する。[ローカルレビューと残存課題](release-security-review.md)

## 検証結果

2026-12-08、macOS 26.6.2 arm64のCLI統合試験16群が合格した。Basic・Preview・Intelligence 0.1とSnapshot 0.2の復号は元のアーカイブとバイト完全一致。RustとOpenSSL 4.1.1・libsodium 1.0.22の独立実装で、暗号化データ、暗号化した鍵、Ed25519署名を相互に照合した。旧CLIは復号して得た0.1を読み取った。

暗号文、タグ、ヘッダー、ブロック順、末尾、署名、公開鍵の改変を拒否した。認証タグが正しくても内側の原本ハッシュが異なる場合は、完全検証、暗号化・復号の出力公開を拒否した。3 MiB級の試料の特定ブロックだけを破損させ、無関係なファイル範囲を読めることと、該当範囲・完全検証・復号の拒否を確認した。POSIX擬似端末で新規パスフレーズの入力・確認ともにechoが無効になり、パスフレーズが表示されないことを確認した。

macOSのRustテストは既定55件、全feature 56件、既定featureなし53件が合格した。個別起動のHTTP TLS試験1件は各構成で除外されている。fmt、全featureのClippy、releaseビルド、Windows x64 CLIのクロスビルド、従来のWeb ReaderのWasm再ビルドが通過した。

Apple Silicon上のDocker DesktopでDebian 12 x86_64とext4を使い、Linuxのスモーク試験6群が合格した。固定ベクトル、旧Linux CLIでの復号出力の読み取り、内側4種類の往復、0.2の2世代と部分読込、誤パスフレーズ・公開鍵・暗号文破損の拒否を確認した。Windows実機での追加検証では、macOSとの暗号化・署名付き交換、端末入力、固定NTFSのACLと一時出力に合格した。[Windows実機の結果](phase5-protection-windows.md)

初回の依存監査に該当した `curve25519-dalek` のAVX-512問題は5.1.0への更新で解消した。再監査ではローカルRustSec DBの1,627件に対し312依存で該当0件、cargo-denyのadvisories、bans、licenses、sourcesの4分類が合格した。重複バージョン警告は10件。鍵用途、nonce、AAD、サイズ境界、出力手順を内部レビューした。[脆弱性情報](https://rustsec.org/advisories/RUSTSEC-2026-0620.html)

既存のSnapshot 0.2統合試験も16群すべて再合格した。独立固定ベクトル、環境情報、テストログと照合用 `SHA256SUMS` を保存した。ZIPのSHA-256は `abfd34740d354c1c068422f7f46ee50c3242afd496e10b6ce9fe8993d75f4573`。

## 再検証

独立固定ベクトル・相互運用試験はPythonの `blake3` とArgon2id対応OpenSSL、libsodiumを使用する。`OLD_AIARC` は0.3の導入前に作成したCLIを指定する。

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --all-features --locked --offline -- -D warnings
cargo test --workspace --all-features --locked --offline
cargo build --workspace --release --locked --offline
python3 -B tests/phase5/protection_vector.py --openssl "$OPENSSL" --libsodium "$SODIUM"
python3 -B tests/phase5/protection.py target/release/aiarc --legacy-cli "$OLD_AIARC" \
  --openssl "$OPENSSL" --libsodium "$SODIUM" --tty
```
