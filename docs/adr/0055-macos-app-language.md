# ADR 0055 macOSアプリの表示言語を保存する

macOSアプリの初期表示を英語にする。SwiftUIの `Settings` シーンを使い、アプリメニューと ⌘＋, から設定を開けるようにする。英語または日本語の選択をアプリの環境設定に保存し、すでに開いているウインドウの表示に反映する。

アプリの文言は英語を原文にし、日本語訳を `ja.lproj/Localizable.strings` で管理する。英語・日本語を画面の `Locale` として渡し、AppKitのファイル選択パネルやメニューなどは選択した言語のリソースを参照する。ファイル名、原本、MCP設定のJSONは入力のまま扱う。FinderのサービスやQuick LookなどmacOSが別プロセスで提供する画面は、macOS側の言語を使う。Quick Look拡張は英語と日本語の両方を同梱し、英語を既定にする。

英語READMEと連携ガイドは英語のメニュー名を使い、日本語の操作手順と既存の日本語UIの画像は日本語READMEから参照できるようにする。[English README](../../README.md)・[日本語README](../../README.ja.md)・[開発状況](../status.md)
