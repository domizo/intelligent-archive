# Windows x64・NTFSでPhase 1を検証する

**必要なのは、本物のx64版Windowsが起動し、ローカルのNTFSボリュームに書き込める環境1台です。** 開発用PC・VMのどちらも使えます。Windows側は標準の64ビットWindows PowerShell 5.1で実行でき、Rust、Python、Visual Studio、GitHub、クラウド契約は不要です。キットと作業用に空き250 MiB以上を目安にしてください。

## このMacでWindowsを用意する場合

1. Microsoftの評価センターで、Windows Server 2022 **x64のOS本体のISO** を選びます。評価条件や登録事項は利用者が確認します。ISOをダウンロードした時点で、このチャットにMac上の保存先を知らせれば、VM準備から作業を再開できます。 [Microsoft評価センター（日本語）](https://www.microsoft.com/ja-jp/evalcenter/evaluate-windows-server-2022)
2. ご自身で準備する場合は、Apple M3 MaxのMacにUTMを用意し、新規VMで **Emulate → Windows → x86_64** を選びます。推奨の試験設定例はメモリ8 GiB、仮想ディスク64 GiBです。起動メディアに取得したISOを指定します。Apple SiliconではCPUをエミュレートするためセットアップに時間がかかります。機能検証には実際のWindowsカーネルとNTFSを使い、速度評価は行いません。 [UTMの入手](https://docs.getutm.app/installation/macos/)・[CPUアーキテクチャ設定](https://docs.getutm.app/settings-qemu/system/)
3. Windowsセットアップで **Standard Evaluation（デスクトップ エクスペリエンス）** を選び、評価条件を確認して、新しく作ったVM専用の空ディスクへインストールします。初期設定後、Windowsを起動します。物理ディスクや既存ボリュームの変更は不要です。 [Windows Serverのインストール手順](https://learn.microsoft.com/ja-jp/windows-server/get-started/install-windows-server)
4. キットの受け渡しにはUSBまたはVMの共有フォルダーを使えます。UTMではGuest ToolsとSPICE WebDAVで専用フォルダーを共有できます。WindowsからZIPをローカルディスクへコピーします。展開・テスト・一時ファイルの置き場所はすべてゲストのNTFSにします。 [UTMフォルダー共有](https://docs.getutm.app/guest-support/sharing/directory/)

既存のIntel/AMD Windows x64 PCを利用できる場合は、次の手順から始めます。Windows on Arm上でx64版CLIを実行する構成は、今回のx64カーネルの検証対象に含めません。

## Windowsでの実行

1. `Intelligent-Archive-Windows-x64-NTFS.zip` をローカルの「ダウンロード」へコピーします。PowerShellで `Get-FileHash "$env:USERPROFILE\Downloads\Intelligent-Archive-Windows-x64-NTFS.zip"` を実行し、このチャットまたはMac上の同名の `.zip.sha256` ファイルで示すSHA-256と照合します。
2. 64ビットのWindows PowerShellで以下を実行します。実行ごとに新規フォルダーを作ります。作業先はユーザーが管理し、OneDrive・ネットワーク共有・ジャンクションを経由しないNTFS上の場所を使ってください。

```powershell
$zip = "$env:USERPROFILE\Downloads\Intelligent-Archive-Windows-x64-NTFS.zip"
$kit = Join-Path $env:LOCALAPPDATA ("AIARC-check-" + [Guid]::NewGuid().ToString("N"))
Expand-Archive -LiteralPath $zip -DestinationPath $kit
Set-Location -LiteralPath $kit
.\run.ps1
```

個人管理の評価VMでスクリプト実行ポリシーにより停止した場合、出所・ハッシュと `run.ps1` の内容を確認後、対象スクリプトにインターネット由来の印があれば `Unblock-File -LiteralPath .\run.ps1` で解除し、`powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\run.ps1` を実行できます。この指定は起動するプロセスだけに適用されます。組織管理の端末では管理者のポリシーに従ってください。 [PowerShellの実行ポリシー](https://learn.microsoft.com/ja-jp/powershell/module/microsoft.powershell.security/set-executionpolicy?view=powershell-5.1)

## 検査と返却

- OSのアーキテクチャ・Windowsビルド・ファイルシステムを記録し、Windows x64・固定ローカルNTFS・64ビットPowerShellを確認します。Wineと他アーキテクチャを合格判定から除外します。
- Rustテスト24件を実行します。同梱したmacOS作成物とLinux作成物に対して、Windowsでfull検証・展開を行い、4通常ファイル・2ディレクトリ、原本合計2,097,196バイトのパス・サイズ・SHA-256を照合します。Windowsでも同じ原本から新規アーカイブを作り、自己検証します。
- 新規のNTFSジャンクションを使い、入力と出力親で拒否すること、リンク先の既存内容が保持されることを確認します。2プロセスでpackとextractの出力名を競合させ、片方だけが成功し、既存ファイルを保護することを確認します。専用ディレクトリでACL継承とpack中断時の非公開も試験します。
- 終了後は **`results` フォルダーだけ** をMacに戻します。成功時は `receipt.json`、`windows.aiarc`、各コマンドのログが入ります。失敗時も同フォルダーをコピーすれば、失敗した検査を確認できます。
- Mac側でこのチャットに返却フォルダーのパスを知らせてください。受領後、元の送付物とのハッシュ対応・Windowsの実行記録を確認し、Windows作成物をmacOSとLinuxの双方でfull検証・展開・原本照合します。すべての結果が揃ってからT15の状態を更新します。

Mac側の再現コマンドはプロジェクトルートで `python3 tests/windows/check_return.py "/path/to/results"`。この作業で準備したローカルのLinuxイメージとCLIを使います。実行結果はこのプロジェクトの `docs/windows.md` および `docs/status.md` で追跡します。
