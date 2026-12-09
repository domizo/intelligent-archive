# ADR 0026　独立した読み取りコマンドからDwarFS Readerを使う

2026-12-08採用。§12.3とR17のDwarFS互換検証は、DwarFS 0.15.10の公開C++ API `filesystem_v2` を使う独立コマンドで行う。上流のライセンスでMIT対象とされるReader・Common・Decompressorをリンクする。試料の作成には既存の独立した `mkdwarfs` を検証環境で起動する。通常のRust ReaderとCLIのビルドは従来の依存関係で行い、試作はC++23の独立したビルドに置く。[DwarFS 0.15.10のライセンス](https://github.com/mhx/dwarfs/blob/v0.15.10/LICENSE)・[Reader API](https://github.com/mhx/dwarfs/blob/v0.15.10/include/dwarfs/reader/filesystem_v2.h)

ローカルの通常ファイルを読み取り専用で開き、シンボリックリンクと特殊ファイルを拒否する。オープン済みのファイル記述子をDwarFSの `file_view` に渡し、`open_mode=read` で `pread` を使う。操作前後に同じ記述子のサイズ・mtime・ctimeを照合する。読み取りではメタデータから通常ファイルを解決し、オフセットと長さの指定をそのままReaderの範囲APIへ渡す。結果をすべて受け取ってから標準出力に書く。[dwarfs-env(7) 0.15.10](https://manpages.altlinux.team/sisyphus/d/dwarfs-tools/dwarfs-env.7.html)

リストは上流のディレクトリーAPIで列挙し、末端の特殊ファイルを `unsupported` として扱う。読み取り時は内部パスをディレクトリー要素ごとに名前で照合し、シンボリックリンクの参照先を開かない。完全検証は上流Readerの `FULL` を利用し、試験時には別途、公式 `dwarfsck` の各原本のSHA-256と合成元のバイト列を照合する。ファイルシステム構造の整合性と、正しい原本を返せたかの検査を独立に行う。[検証の範囲と再実行手順](../phase5-dwarfs-reader.md)
