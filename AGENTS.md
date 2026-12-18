# Intelligent Archive の開発ルール

- 開発の基準は DEVELOPMENT_SPEC.md。Phase 5の公開状況は `docs/status.md`、ローカルの開発工程・詳細な検証記録は `docs/internal/status.md` で追跡する。GitHub等への公開、外部サービスの契約、正式ライセンス・配布IDの決定、証明書変更には別途開発者の承認が必要。
- 公開向け資料は既存の `DEVELOPMENT_SPEC.md`、`DEVELOPMENT_SPEC.en.md`、`docs/` 等で管理する。内部向けの追加仕様・研究候補・進捗は `.gitignore` で除外する `docs/internal/` に置き、開発時に参照する。内部資料の内容を公開向け文書・コード・コミット・PR・配布物へ含めるには開発者の明示的な承認が必要。GitHubへの反映や配布物の準備では `.local-ia/publication-exclusions.md` も確認し、別の公開用チェックアウトへコピーする場合は内部資料のディレクトリごと除外する。
- GitHubへ送信する際は、ローカルの公開除外ポリシー `.local-ia/publication-policy.json` を使用する `script/check_publication_scope.py` の `pre-push` フックを公開用チェックアウトで有効にする。新しいチェックアウトでは同スクリプトに `--install-hook --repo-root <公開用チェックアウト> --policy <ローカルポリシーのパス>` を指定して設定する。送信予定の全新規コミットと送信先端を検査し、内部扱いパス・ローカル専用の検出語・内部原本との一致が0件の場合に送信する。GitHub Actionsの必須securityジョブでも公開パス規則を検査する。PRや配布物の公開前点検も行う。
- 変更前に仕様・関連する呼び出し元・既存実装・テストを調査する。新しい関数や依存を追加する前に再利用を検討し、長期の互換性を考慮する。
- Basic の可逆性、部分読み込み、外部通信不要、安全な新規出力を維持する。データとパスは不信入力として扱い、サイズ・参照・リソース予算を検査する。失敗時に既存データを置き換えない。
- ワイヤ形式を変更するときは spec/format-0.1.md、固定ベクトル、互換性テスト、docs/adr を同時に更新する。重要な仕様変更・安全要件の緩和は事前に相談する。
- 計画のタスクID・実行結果と未公開の証跡は `docs/internal/status.md`・`docs/internal/evidence/` で追跡する。公開可能な実装状況・検証概要を `docs/status.md` と公開用技術資料へ反映する。公開する測定値からは実機名、ローカルパス、ネットワーク・アカウント識別情報を取り除く。計画上、開発者の判断が必要な事項は推奨案と共に簡潔に質問し、終了時は全体進捗を百分率で示す。
- 検証は cargo fmt --all -- --check、cargo clippy --workspace --all-targets --locked -- -D warnings、cargo test --workspace --locked、cargo build --workspace --release --locked。実測環境と未実行項目を明記する。
- 利用者のファイルや秘密情報を外部へ送信しない。測定には合成データまたは利用許諾のあるデータを用いる。終了したテストの数と性能目標の達否を別に記録する。
- AI直接アクセスは spec/Intelligent_Archive_AI_Direct_Access_Addendum.md と spec/ai-access.md に従う。Basicの固定ベクトルを変換せず、原本範囲は既存Readerで検証する。MCPからの索引生成、原本展開、ホストパス指定を許さない。メタデータ・索引・原本DATAの読込量は区別して測る。
- DAに変更がある場合は基本ゲートに加え、`cargo test --workspace --all-features --locked` と `cargo build --release --locked -p aiarc-cli --features mcp` を実行し、生成したCLIを `python3 crates/aiarc-mcp/tests/stdio.py target/release/aiarc` で検査する。
