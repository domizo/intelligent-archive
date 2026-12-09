# Intelligent Archive の開発ルール

- 開発の基準は DEVELOPMENT_SPEC.md。Phase 5の実装・検証範囲と進捗は docs/status.md で追跡する。GitHub等への公開、外部サービスの契約、正式ライセンス・配布IDの決定、証明書変更には別途開発者の承認が必要。
- 変更前に仕様・関連する呼び出し元・既存実装・テストを調査する。新しい関数や依存を追加する前に再利用を検討し、長期の互換性を考慮する。
- Basic の可逆性、部分読み込み、外部通信不要、安全な新規出力を維持する。データとパスは不信入力として扱い、サイズ・参照・リソース予算を検査する。失敗時に既存データを置き換えない。
- ワイヤ形式を変更するときは spec/format-0.1.md、固定ベクトル、互換性テスト、docs/adr を同時に更新する。重要な仕様変更・安全要件の緩和は事前に相談する。
- docs/status.md でタスクIDと実行結果を追跡する。計画上、開発者の判断が必要な事項は推奨案と共に簡潔に質問し、終了時は全体進捗を百分率で示す。
- 検証は cargo fmt --all -- --check、cargo clippy --workspace --all-targets --locked -- -D warnings、cargo test --workspace --locked、cargo build --workspace --release --locked。実測環境と未実行項目を明記する。
- 利用者のファイルや秘密情報を外部へ送信しない。測定には合成データまたは利用許諾のあるデータを用いる。終了したテストの数と性能目標の達否を別に記録する。
- AI直接アクセスは spec/Intelligent_Archive_AI_Direct_Access_Addendum.md と spec/ai-access.md に従う。Basicの固定ベクトルを変換せず、原本範囲は既存Readerで検証する。MCPからの索引生成、原本展開、ホストパス指定を許さない。メタデータ・索引・原本DATAの読込量は区別して測る。
- DAに変更がある場合は基本ゲートに加え、`cargo test --workspace --all-features --locked` と `cargo build --release --locked -p aiarc-cli --features mcp` を実行し、生成したCLIを `python3 crates/aiarc-mcp/tests/stdio.py target/release/aiarc` で検査する。
