# ADR 0056 macOS配布物の署名と依存ライセンスの梱包

## 決定

Developer ID Applicationによる配布署名では、選択した証明書を固定し、内側の実行ファイルから外側のDMGまで個別に検証する。厳密な署名検証に加えて `codesign` の `Timestamp=` を要求する。署名または検証が失敗した場合は最終ファイル名で配置しない。ローカルで署名工程を試すためのアドホック署名も提供する。[Appleのセキュアタイムスタンプ仕様](https://developer.apple.com/documentation/technotes/tn3161-inside-code-signing-certificates/)

依存ライセンスは固定済みのCargo解決結果を参照してオフラインで生成する。対象はmacOS arm64でリンクされる依存。GUI・Quick Lookと同梱MCP CLIの集合、Claude拡張のMCP CLI、単体CLIの全機能構成を区別する。各構成の著作権・ライセンス文と再現用の一覧を同梱する。GUI版では、DMGの利用者とアプリをコピーした利用者の双方が同じ表示を参照できるようにする。

英語と日本語の初回設定ガイドをDMGのルートに置く。各ガイドは独立して参照できるようにし、Applicationsから起動する手順とアプリで英語から日本語に切り替える手順を示す。

## 影響

アーカイブ形式、アプリの機能、ネットワーク依存は従来どおり。配布用の署名時にはAppleのタイムスタンプ取得が必要になる。公証は署名後に承認を得て別途実行する。製品ライセンスの決定も別途行う。[配布手順](../release-distribution-signing.md)・[製品ライセンスの比較](../product-license-options.md)
