# ADR 0043　Quick Lookで選択した画像と動画を表示する

2026-12-09。Finderで既存のBasicアーカイブを開き、一覧で指定した画像や動画を原本から表示できるようにする。

Quick Lookの初期画面では、従来の読み取り上限で概要、先頭48項目、埋め込みプレビューを取得する。原本DATAの読み取りは画像・動画を選んだ後に開始する。選択時の読み取りハンドルは、初期検証済みのディレクトリダイジェストと項目IDを照合したうえで開く。Rust側で範囲・圧縮チャンク・原本のファイルハンドルを検証し、選択を切り替えるか画面を閉じたら読み取りを取り消す。BasicとPreviewのワイヤ形式は共用する。

JPEG・PNG・HEIC・HEIFは選択した項目を最大32 MiBまでメモリに読み、ImageIOでファイル種別、寸法と画素数を確認してから、長辺2048 px以下で表示する。MP4・MOVはAVFoundationが処理できる自己完結型に限る。再生前に保護されたメディアや外部トラック参照を拒否し、トラック数と映像寸法を確認する。再生画面にはAppKitの `AVPlayerView` を使う。[AppleのAVPlayerView](https://developer.apple.com/documentation/avkit/avplayerview)

動画のデータはプロセス内の専用URLに対するAVFoundationの要求に応じて、1回最大256 KiBずつ返す。再生に先立つメタデータの読込は8秒・16 MiBに制限する。動画ファイル全体をバッファに保持する構成や、元のパスへの展開・ステージングを必要としない。Quick Look拡張のApp Sandboxを維持し、外部再生も無効にする。[Appleのメディア読み取り要求](https://developer.apple.com/documentation/avfoundation/avassetresourceloadingdatarequest)

表示・再生の失敗は選択項目内で扱い、一覧と埋め込みプレビューの読み取りを保つ。対応コーデックはホストのAVFoundationに依存する。 [実装と検証結果](../quick-look-media.md)
