# 開発状況

Intelligent Archiveは可逆保存、検証付きの部分読み込み、デスクトップAIからの直接アクセスを提供する。利用可能な機能や制限は[開発仕様書](../DEVELOPMENT_SPEC.md)と[利用ガイド](usage.md)を参照する。

## Basicとアーカイブ形式

Basic 0.1はRaw/Zstandard、チャンクの重複排除、独立チャンクの検証付き読み込みを実装した。Snapshot 0.2と保護形式0.3については個別の形式仕様と検証結果を公開している。

- [Basic 0.1](../spec/format-0.1.md)・[構成](architecture.md)・[検証結果](verification.md)
- [Snapshot 0.2](../spec/format-0.2.md)・[保護形式0.3](../spec/format-0.3.md)
- [圧縮と展開のベンチマーク](benchmarks.md)・[安全性と依存監査](security.md)

## AI Direct Access

既存のBasicを対象に、許可されたローカルAIからメタデータ、検索、検証付き原本読み込みを利用できる。対応範囲と制限、macOS・Linux・Windowsでの検証結果を実装報告にまとめている。

- [AI直接アクセスの仕様](../spec/ai-access.md)・[実装・検証報告](ai-direct-access.md)
- [デスクトップAI連携ガイド](desktop-ai-setup.ja.md)

## アプリとSDK

macOSアプリ・Finder Quick Look、Windowsビューアー、Python SDK、Web Readerの各利用方法と技術資料を参照できる。

- [macOSアプリとFinder](phase2.md)・[初回設定ガイド](macos-local-ai-setup.md)
- [Windowsビューアー](phase4-windows-viewer.md)・[Python SDK](phase4-python.md)・[Web Reader](phase4-web-reader.md)
- [公開リリース](https://github.com/domizo/intelligent-archive/releases)・[macOSビルド27とソースの対応](source-provenance.md)

## 公開資料

- [日本語README](../README.ja.md)・[English README](../README.md)
- [開発仕様書（日本語）](../DEVELOPMENT_SPEC.md)・[Development specification (English)](../DEVELOPMENT_SPEC.en.md)
- [設計判断](adr/README.en.md)・[MITライセンス](../LICENSE)
