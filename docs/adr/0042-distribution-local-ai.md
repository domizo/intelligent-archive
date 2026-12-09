# ADR 0042　macOSのDMG候補にローカルAIを同梱する

2026-12-09。macOS候補のアプリに、開いているBasicを対象としたローカルAI機能を同梱する。

- 配布用Bundle IDは `dev.domizo.intelligentarchive` を使う。Finderサービス、書類型、Quick Look拡張を含む既存の.appに、XPCサービス、MCP対応CLI、Python中継を加える。GUIに追加のネットワークのエンタイトルメントは要求しない。ローカルAIヘルパーは内包するアプリとのXPC接続を確認し、Codexと推論サーバーはループバックに限定する。
- モデル、Python、Codex、llama.cppは各Macで準備する。モデルはLM Studioの既定の場所から検出し、別の場所にあるGGUFはアプリから選べるようにする。設定確認でモデルのロードや推論は開始しない。モデルを含む実行環境の導入方法はDMG内にも置く。[初回設定](../macos-local-ai-setup.md)
- 候補は既存のDeveloper IDで内側から署名し、読み取り専用DMGに格納する。このMacでの検証はタイムスタンプなしで行う。公開の際はセキュアタイムスタンプ付きの署名、公証、通常のGatekeeperでの導入確認を別途行う。[Appleの署名・梱包手順](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution)
