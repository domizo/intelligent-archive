# Windows向けの検証

2026-12-08 JST。Windows 11 Pro x64実機の固定NTFSドライブでRustテスト24件が成功し、macOS arm64・Linux x86_64・Windows x86_64間の全6方向でアーカイブ交換試験T15に合格した。同じ実機で検証キットを再実行し、中断時の出力保護を含む全11項目が合格した。Mac側でも再試験の返却ZIPを厳格モードで検証し、終了コード0を得た。

## R06のWindows実機ビルド

同じWindows 11 Proビルド22631の固定NTFS上で、Rust 1.100.1の `x86_64-pc-windows-gnullvm` を使い、ソースからCoreとCLIをビルドした。Windows側の14ステップはすべて終了コード0。fmt、全ターゲット・全機能のClippy、標準構成と既定機能無効の各24テスト、releaseビルドが成功した。Windows上でビルドしたCLIを使い、macOS・Linux・Windowsの各作成物を全件検証・展開した。Windows作成物はmacOSとLinuxでも原本と一致した。 [R06実行記録](r06.md)

## NTFS検証キットの再試験

2026-12-08 01:56 JST、Windows 11 Proビルド22631・x64・固定NTFSで実行。初回と同じCLI、5本のテスト実行ファイル、macOS/Linux作成物を使い、検証用PowerShellの中断観測を変更した。新しいランナーは書き込み中の一時ファイルを共有読み取りで開き、64バイトのヘッダーを過ぎた位置でデータを1バイト読み取ってからテスト用の子プロセスを停止する。

| 検査 | 観測 |
|---|---|
| コアとCLI | Rustテスト24/24件、キットの全11チェックが合格。Windows受領書は `passed`。 |
| NTFSのジャンクション・ACL | 入力内および出力親のジャンクションをコード7で拒否し、リンク先の保護ファイルを保持した。展開ディレクトリと配下の通常ファイルで親ACLを継承した。 |
| 同名の出力競合 | pack・extractとも起動順で終了コード0・7。勝者の出力を原本と照合し、既存出力への再試行でも保存済み内容が一致した。 |
| pack中断 | 作業ファイルを発見し、データを実際に読めた後に停止を要求した。子の終了コードは `-1`。最終名のアーカイブは存在せず、保護ファイルのSHA-256は一致した。 |
| 交換 | WindowsがmacOS・Linux作成物をfull検証・展開し、再試験のWindows作成物（1,053 B）をmacOS・Linuxがfull検証・展開した。各方向で通常ファイル4件・ディレクトリ2件を照合し、2,097,196バイトが一致。先行するmacOS↔Linuxと合わせ全6方向が合格した。 |

再試験の返却ZIPは11,339 B、SHA-256は `d37ea33e8ef927457b456629b0de74281db09632bbbfc70ec3597eb55fc36e64`。Windows作成物のSHA-256は `cab4cb66a887faed38504cc593ef78bd182a5e9db61a1f06b14a12c3ad70ed9b`。Windowsでの展開時には、POSIX権限と一部の更新時刻に関する警告を記録した。

```sh
python3 tests/windows/check_return.py target/validation/windows-recheck/AIARC-check-b66b14075a1e4a93b4518658b4c652ce-results.zip
```

## Windows実機の初回結果

利用者が選んだWindows PCで、Windows 11 Pro 10.0.22631（ビルド22631）、ネイティブAMD64カーネル（`0x8664`）、固定NTFS、Windows PowerShell 5.1.22621.4391を確認した。検証キットの実行終了は2026-12-08 01:45 JST。Macには別途、UTM 5.0.9用にx86_64・8 GiB・64 GiBのVMを準備した。Windows ServerのISOを特定できず、このVMにはOSをインストールしていない。

| 検査 | 実行結果 |
|---|---|
| RustとCLI | Core単体2件、ファイル操作5件、Reader 7件、形式8件、CLI契約2件、計24/24件に成功。配布したCLIと5本のテスト実行ファイルのSHA-256を受領書と照合した。 |
| macOS・LinuxからWindowsへ | 各作成物で `verify --full`・展開に成功。4通常ファイルの全2,097,196バイトと2ディレクトリを原本と照合した。Windowsの展開ログには、POSIX権限と更新時刻の復元に関する警告が残った。試験では全パスとファイル内容の一致を確認した。 |
| WindowsからmacOS・Linuxへ | 実機で作成・自己検証した `windows.aiarc` は1,053バイト。受領後に両OSでfull検証・展開・原本照合に成功。既に実測したmacOS・Linux間の双方向を合わせ全6方向が合格。[macOS・Linux側の検証](linux.md) |
| 再解析ポイント・ACL | 入力側と出力親のNTFSジャンクションを拒否し、リンク先に用意したファイルの内容と項目数を保持した。展開先のディレクトリとファイルで親ACLの継承を確認。 |
| 出力競合 | 同名出力に対する2プロセスの終了コードは起動順にpackが0・7、extractが7・0。勝者のアーカイブと展開ツリーを照合し、既存出力への再試行後もアーカイブと既存ファイルの内容が保持された。macOS・Linuxでも両操作で一方だけが成功した。 |
| pack中断 | `process-interruption` のみ失敗。初回の受領書は観測したステージングのサイズ、停止要求、子の終了コード、最終名の有無を個別に記録しておらず、失敗理由は未特定。上記の再試験で中断時の最終名の非公開を確認した。 |

初回の返却ZIPは15,066バイト、SHA-256は `adae37f4607f1b95455f49db4efd266d1584cf02a9653fc9fd6961001e7d7fdc`。収録された `windows.aiarc` のSHA-256は `8579ff40d03a36ab7addde809c24f3de2a02c16d1687fc551abe483cc6a0d45c`。Macでは次のコマンドが終了コード0となった。受領書全体の合否は中断試験を含めて判定する。 [受領側の検証コード](../tests/windows/check_return.py)

```sh
python3 tests/windows/check_return.py --exchange-only target/validation/results.zip
```

送付した初回キットは4,749,565バイト、SHA-256は `27ee3d24870eb020b7bdfb0f8ca3acf0c3d4d6132f055bea5158566090954cbd`。初回ZIPを `target/validation/first-run-kit/` に保存した。実行ファイルと交換用入力は両キットで同一。事前検査では再配置した5本のテストがWine上で24/24件成功した。Windows用の起動ファイルはZIPのSHA-256を確認し、専用の新規ディレクトリで検証を行う。 [セットアップと返却手順](windows-native.md)

## クロスビルド

Rust 1.100.1の `x86_64-pc-windows-gnullvm` とLLVM-MinGW 20261202 UCRTを組み合わせた。Rustの通常のGNUターゲットはlibgccを要求するため、LLVMランタイムを使うgnullvmを選択した。LLVM-MinGWのmacOSユニバーサル配布物のSHA-256は `cbf33e0d169989c45f250c01e22f6db85471def1c53474a9b408419de2f2e4fa` と照合した。[LLVM-MinGWリリース](https://github.com/mstorsjo/llvm-mingw/releases/tag/20261202)

LLVM-MinGWのbinをPATHに追加したシェルで次を実行する。

```sh
rustup target add x86_64-pc-windows-gnullvm
export CC_x86_64_pc_windows_gnullvm=x86_64-w64-mingw32-clang
export AR_x86_64_pc_windows_gnullvm=llvm-ar
export CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_LINKER=x86_64-w64-mingw32-clang
cargo build --workspace --release --locked --target x86_64-pc-windows-gnullvm
cargo test --workspace --locked --target x86_64-pc-windows-gnullvm --no-run
```

両コマンドとも終了コード0。成果物は `target/x86_64-pc-windows-gnullvm/release/aiarc.exe`。テスト実行ファイル7本がリンクできた。

### Windows x64向けPython wheel

同じRustターゲット・LLVM-MinGWの環境変数を使い、macOSで検証済みのソース配布物からビルドできる。maturin 1.16.0をPATHに置き、プロジェクトのルートで実行する。ソースは一時ディレクトリに展開し、RustとCの診断に埋め込まれるパスはビルド用の表記に揃える。[ソース配布物の作成](phase4-python.md#ビルドと再検証)

```sh
sdk_root="$PWD"
sdk_src="$(mktemp -d /private/tmp/ia-sdk-src.XXXXXX)"
tar -xzf target/phase4-python/dist/intelligent_archive-0.1.0.tar.gz -C "$sdk_src"
(
  cd "$sdk_src/intelligent_archive-0.1.0" || exit 1
  export RUSTUP_TOOLCHAIN=1.100.1
  export CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_RUSTFLAGS="--remap-path-prefix=$sdk_root=/build --remap-path-prefix=$sdk_src=/src"
  export CFLAGS_x86_64_pc_windows_gnullvm="-ffile-prefix-map=$sdk_root=/build -ffile-prefix-map=$sdk_src=/src"
  maturin build --release --locked --offline --target x86_64-pc-windows-gnullvm \
    --target-dir "$sdk_root/target/phase4-python/build" --out "$sdk_root/target/phase4-python/dist"
)
```

生成したwheelのタグは `cp310-abi3-win_amd64`。PEヘッダーはAMD64で、拡張モジュールがインポートするPythonの101シンボルを、公式CPython 3.13.17 x64組み込み配布物の `python3.dll` のエクスポートと照合した。他のリンク先はWindowsシステムDLLとAPIセットだった。

## Wineでのテスト

同じRustターゲットで生成したテスト7本を専用prefixで実行した。テストは全24件成功した。内訳はフォーマット8件、Core単体2件、CLI契約2件、ファイルシステム5件、Reader 7件。Windows用のジャンクション検出テストは `cmd /d /c mklink /j` で作成したジャンクションをpackが拒否し、出力されないことを確認した。各テストexeの実行形式は `wine <test.exe> --test-threads=1`。WineのドライブはmacOS上にあり、ネイティブのNTFSやWindowsのアクセス制御の実測値には含めない。

## Wineでの交換試験

専用のWine prefix内に、通常ファイル1,048,832 bytes、空ファイル、空ディレクトリを含む入力を作成した。通常ファイルは0〜255のバイト列を4,097回繰り返した合成データ。Wineはローカル開発ツールとして別途展開した。使用した安定版のSHA-256は `b50dc50ec7f41d58b115a6b685d4d1315ba3c797bd3aa0f49213f2703cb82388`。[Wine macOSビルド](https://github.com/Gcenx/macOS_Wine_builds/releases/tag/11.0_1)

| 作成 | 検証と展開 | 観測した結果 |
|---|---|---|
| 固定Golden fixture | Windows PE / Wine | `verify --full --json` が終了コード0 |
| macOSネイティブ | Windows PE / Wine | full検証・新規展開成功。原本全バイト、空ファイル、空ディレクトリが一致。POSIX mode非対応の警告を取得 |
| Windows PE / Wine | macOSネイティブ | pack、full検証・新規展開成功。原本全バイト、空ファイル、空ディレクトリが一致 |

さらに、最終CLIで共通の[相互運用テスト](../tests/exchange.py)を実行した。こちらは2,097,196論理bytes・6エントリで、同一原本、空ファイル、日本語名の空ディレクトリを含む。macOSとLinuxの両成果物をWindows PE/Wineでfull検証し、新規展開して独立生成した期待値と照合した。Wine上のWindows PEが生成した1,069 bytesのアーカイブ（SHA-256 `a6471c10fda4f5cbc369fc49b44fa852fbae7706c2dae97956200aa6adc59357`）もmacOSとLinuxの双方で同じ検証に合格した。LinuxでのCLIと全24テストは最終変更後に再ビルド・再実行した。

R06は利用者指定のローカル3環境で合格した。GitHubホストのジョブは未実行。 [3 OSの検証結果](r06.md)・[進捗表](status.md)
