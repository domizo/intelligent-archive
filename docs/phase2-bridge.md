# macOSアプリとQuick LookのCore接続

アプリと2つの拡張は同じRust静的ライブラリをリンクする。Swift側は、入力URLのアクセス権とCの読み取りハンドルを参照が終わるまで保持する。Cの文字列はUTF-8のポインタ・長さの組で、所有権は呼出元にある。戻り値はRustが確保し、Swiftがコピーして同じライブラリの `ia_result_free` で一度だけ解放する。CのエラーコードはCLIの3〜7に加え、引数不正が2、キャンセルが8、捕捉したRustパニックが9。パニックはC境界で捕捉する。Cの呼出元は、受け取ったハンドルとバッファの寿命を守る必要がある。[Cヘッダ](../crates/aiarc-ffi/include/aiarc.h)・[Swiftラッパー](../apps/macos/Shared/ArchiveBridge.swift)

### 作成・展開・一覧

操作ごとに1つの `ArchiveJob` を生成する。UIは別スレッドから処理済み論理バイト数を読める。キャンセルはチャンク境界、展開計画、公開直前などで確認する。OSの同期I/Oが返るまで待つ場合がある。排他公開を開始した後のキャンセル要求では、完成した出力が返る場合がある。展開には1〜4,096件の選択パスを渡す。空の選択はエラーとする。

一覧はアーカイブ内の相対パスに対する部分一致に対応する。大文字・小文字とUnicodeの合成・分解表記をそろえて照合する。1ページは最大200件、検索文字列はUTF-8で512バイト以下。1回につき最大4,096個のメタデータ項目を走査し、残りの位置をカーソルとして返す。アプリは空の検索結果でカーソルが返った場合に、次の範囲を調べる。各パスには形式仕様の4,096 UTF-8バイト上限が適用される。

### Finderの読み取り予算

`ia_quicklook` はファイルを一度開いて構造を検証し、概要、先頭48項目、代表プレビュー最大1件を返す。METAの入力は1 MiB、CBORデコーダの割当会計は16 MiB。これに別途、検証済み参照の配列、Preview索引、JSON、Swiftの表示領域が加わる。これはプロセス全体のRSS上限とは別の数値である。

Readerへの実I/Oは4 MiB・64回が上限。区間を記録し、構造検証後に正本DATA領域との重なりを調べ、以後その領域への読み取りを拒否する。結果には実読込バイト数とDATAに重なった実読込バイト数が含まれる。埋め込みプレビューを個別に検証できない場合、取得できた概要・一覧と診断を返す。METADATAやPreview索引の検証失敗、時間超過ではSwiftにエラーを返す。750 msの期限はI/Oの前後、解析の段階境界および結果生成後に確認する。ブロック中のシステムコールを強制停止する期限ではない。

アプリとQuick Lookは、選択した画像・動画の範囲取得に同じメディア用の読み取りハンドルを使う。ハンドルを取得するときは上記の読み取り予算でメタデータを開き直し、ディレクトリダイジェストと項目IDを照合する。その後、選択した項目の範囲に限り、別途バイト数とチャンク数を制限して原本DATAを読む。[メディアの対応形式と上限](quick-look-media.md)

アプリが `ia_open` でアーカイブを開いたときは、従来の概要JSONに検証済みディレクトリのダイジェスト `archive_digest` を追加して返す。アプリはこの値を原本プレビューに渡す。旧検索関数 `ia_quicklook_search` はABI v1との互換性を維持するため静的ライブラリに残す。ビルド14のQuick Look拡張にはこの関数がリンクされていない。[Cヘッダー](../crates/aiarc-ffi/include/aiarc.h)

### ローカル再現手順

対象はmacOS arm64、デプロイメントターゲット14.0。ネイティブ依存のオブジェクトも同じ最小OSでビルドするため専用のCargo出力先を使用する。workspace直下で実行する。

```sh
source .local-ia/env
export MACOSX_DEPLOYMENT_TARGET=14.0
export CARGO_TARGET_DIR="$PWD/target/phase2/macos14"
cargo build --workspace --release --locked --offline
mkdir -p target/phase2/ci
xcrun clang -std=c11 -mmacosx-version-min=14.0 -Wall -Wextra -Werror \
  crates/aiarc-ffi/tests/abi.c "$CARGO_TARGET_DIR/release/libaiarc_ffi.a" \
  -o target/phase2/ci/ffi-c
target/phase2/ci/ffi-c fixtures/basic-0.1.aiarc
xcrun swiftc -swift-version 5 -O -target arm64-apple-macos14.0 \
  -import-objc-header crates/aiarc-ffi/include/aiarc.h \
  apps/macos/Shared/ArchiveBridge.swift tests/macos/BridgeChecks.swift \
  -L"$CARGO_TARGET_DIR/release" -laiarc_ffi -o target/phase2/ci/bridge-checks
target/phase2/ci/bridge-checks "$PWD/target/phase2/ci"
```

Swift検証では64 MiBの単一ファイルを使用する。pack・extractともに実際の処理バイトが0より大きく総量未満になった時点でキャンセルし、最終出力とステージングが残らないことを確認する。試験の親ディレクトリには物理パスを指定する。BasicとPreviewは実際に作成し、UTF-8プレビューまでSwiftで復号する。[Swift試験](../tests/macos/BridgeChecks.swift)・[C試験](../crates/aiarc-ffi/tests/abi.c)
