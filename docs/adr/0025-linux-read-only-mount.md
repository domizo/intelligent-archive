# ADR 0025　Linux FUSEでBasicアーカイブを読み取り専用マウントする

2026-12-08採用。§12.3とR17の検証では、Linux向けの独立した実験コマンド `aiarc-mount` に `fuser` 0.18.0を採用する。fuserにデバイス通信とマウント手順を委ね、アーカイブを解釈する処理は既存の `ArchiveReader<LocalFile>` を使う。依存とlockfileを実験用クレートに置き、プロジェクトの通常のビルドからは独立させる。[fuser 0.18.0](https://docs.rs/crate/fuser/0.18.0)・[LinuxカーネルのFUSE仕様](https://www.kernel.org/doc/html/latest/filesystems/fuse/fuse.html)

仮想ルートのinodeを1、既存レコードのinodeをファイルID + 1とする。親子関係と名前は検証済みのCoreメタデータから構成する。レコード順でディレクトリーを列挙し、次の項目番号をFUSEの再開位置として返す。通常ファイルを開くときは直接I/Oを指定し、指定位置とEOFから決めた範囲をCoreに渡す。対象チャンクのBLAKE3とオープン中のアーカイブの同一性を確認し、異常時は `EIO` を返す。アーカイブ全体と原本digestの照合は `aiarc verify --full` で行う。

所有者限定のFUSEセッションと `ro,nodev,nosuid,noexec,default_permissions` を使用する。マウント中の所有者は呼び出し元のUID/GID、権限は通常ファイル0444・ディレクトリー0555に固定する。元のmtimeを表示する。マウント先の物理ディレクトリー、所有者、祖先の書き込み権限、空であることを確認し、`statx` のマウントルート属性で既存マウントへの重ね掛けを防ぐ。Linux 5.8以降で提供される属性を起動時に要求する。[statx(2)](https://man7.org/linux/man-pages/man2/statx.2.html)

Docker Desktop内のLinuxで実マウントを検証する。通常のビルドと試験用マウントは別コンテナとし、マウント側のデバイスとcapabilityは `/dev/fuse` と `CAP_SYS_ADMIN` に限定する。Linuxのユーザー環境に応じて `fusermount3` が使用される。macOSとWindowsはマウント基盤の追加評価を要する。[再実行手順と検証範囲](../phase5-mount.md)
