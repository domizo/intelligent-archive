# ADR 0037 macOSの正式配布用識別子

2026-12-09採用。開発者が指定した `dev.domizo.intelligentarchive` をmacOSアプリのBundle IDにする。Quick Look拡張はその子ID `.preview` と `.thumbnail`、エクスポートするUTTypeは `.archive` を使う。CLIの署名識別子は `.cli`、CLIを同梱するDMGは `.cli.dmg` とする。

アプリの書類宣言とQuick Look拡張の対応型に同じUTTypeを指定する。型とBundle IDはmacOS上の関連付けに使用し、`.aiarc` 拡張子、MIME型 `application/x-aiarc`、アーカイブ形式は維持する。旧開発版を登録した検証機では仮のUTTypeが先に解決されるため、正式版の受け入れ試験では実際の解決先と拡張の実行パスを確かめる。 [Phase 2の試作時の判断](0008-macos-quicklook.md)・[Appleの型宣言仕様](https://developer.apple.com/documentation/uniformtypeidentifiers/defining-file-and-data-types-for-your-app)

正式配布候補はDeveloper ID Applicationとセキュアタイムスタンプで署名する。Quick Look拡張を先に署名し、その後アプリを署名する。実行ファイルはHardened Runtimeを使い、アプリと拡張には定義済みのApp Sandbox権限を適用する。正式配布には、アプリとCLIそれぞれの署名・公証済みDMGを使う。 [Appleのコード署名手順](https://developer.apple.com/documentation/xcode/creating-distribution-signed-code-for-the-mac/)・[配布作業の記録](../macos-app-distribution.md)
