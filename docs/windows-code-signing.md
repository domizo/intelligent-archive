# Windows CLIのコード署名準備

2026-12-09（JST）。対象は公開用候補ZIPに入るWindows x64の `aiarc.exe`。固定済みのPE32+実行ファイルとZIPから取り出した `aiarc.exe` のバイト列が一致し、PEの証明書テーブルが空であることを確認した。署名前のCLIをWindows 11実機の固定NTFSで検証した記録は、そのSHA-256に対応する。[公開用候補とWindows実機の検証](phase5-public-build.md)

## 正式署名の前提

公開信頼のAuthenticode署名には、Microsoft Trusted Root Programで信頼されるCAにつながるコード署名証明書と、その秘密鍵を使える環境が必要。署名用証明書のEKUは `Code Signing`（`1.3.6.1.5.5.7.3.3`）。公開信頼の証明書では、秘密鍵の生成・保管・使用をCAの基準に合うハードウェアで行う。採用候補には、CAが認めるUSBトークンと、HSMを使うクラウド署名サービスがある。Windows SDKのSignToolでAuthenticode署名を付け、RFC 3161タイムスタンプをSHA-256で要求する。[Microsoftの署名手順](https://learn.microsoft.com/en-us/windows/win32/seccrypto/using-signtool-to-sign-a-file)・[MicrosoftのSmart App Control要件](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/code-signing-for-smart-app-control)・[CA/Browser Forum §6.2.7](https://cabforum.org/working-groups/code-signing/requirements/#627-private-key-storage-on-cryptographic-module)

個人名義で申し込む場合、個人確認型のコード署名証明書（IV）を扱う公開CAが候補になる。申込先を決める前に、申込者の居住地の対象可否、公開される発行者名、鍵の保管方法、本人確認で提出する情報を確認する。Microsoft Azure Artifact SigningのPublic Trustは、個人は米国・カナダが対象で、日本は組織向け対象地域に含まれる。CertumのOSS向け証明書は、公開済みプロジェクトと申込者の関係が公式要件に含まれる。EV署名でもSmartScreenの評価が蓄積するまで警告が出る場合がある。[個人確認型証明書の例](https://www.ssl.com/products/software-integrity/code-signing/iv/)・[Microsoftの対象地域](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart#prerequisites)・[CertumのOSS向け要件](https://support.certum.eu/en/code-signing-required-documents/)・[MicrosoftのSmartScreen評価](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation)

## ローカルでの実測

osslsigncode 2.16のmacOS arm64版を公式リリースから取得し、公開されたアセットのSHA-256を照合してから作業領域で実行した。期限1日の合成CAとコード署名用証明書をファイルとして生成し、コピーした `aiarc.exe` にSHA-256のAuthenticode署名を付けた。一時秘密鍵は試験終了時に削除した。検証時は試験用CAをファイルで明示し、システムの信頼ストアは変更していない。[公式アセットとSHA-256](https://github.com/mtrojnar/osslsigncode/releases/expanded_assets/macos-arm64-2.16)

| 照合内容 | 結果 |
|---|---|
| 署名前の候補CLI | SHA-256 `d728e6d3cdeadb0807d639e40b87566e3e162b6a72e84290e35bcff5ea5bf35b` |
| 署名した試験用コピー | SHA-256 `e6dbf71fc9a3efc4cd7d5ec44fc268dfeee92732adc6b9a75522417f812cfffd` |
| 試験用CAを明示して検証 | SHA-256のファイルダイジェストと署名の検証に成功 |
| 署名前のPE、既定の信頼設定での試験用署名、署名対象部分の1バイト変更 | 3件とも検証が拒否 |
| 署名後のローカルパス検査 | 0件 |
| 署名したCLIをWine 11.0で実行 | バージョン表示、旧版固定ベクトルの復号、原本との全バイト一致、完全検証、既存出力の保護に合格 |

正式な公開CAチェーン、RFC 3161タイムスタンプ、Windowsネイティブの信頼ポリシーとSmartScreenは正式署名後の確認項目。試験用の実行ファイルと公開証明書、ログはローカルに保管した。

## 承認後の署名と梱包

証明書取得・本人確認・外部サービス契約は、申込先と方式をユーザーが承認してから進める。タイムスタンプ要求は外部の時刻認証局へ送信するため、その接続先を事前に確認する。USBトークン等を使う場合は、発行者の手順に沿ってWindowsの署名端末から鍵を利用できるようにする。SignToolはWindows SDKのものを使う。CAがSignTool対応の鍵プロバイダーを提供する場合は、その案内に従う。[SignToolの仕様](https://learn.microsoft.com/en-us/dotnet/framework/tools/signtool-exe)

次のコマンド例は、合意済みの証明書が現在のユーザーの `My` ストアから見え、承認済みのRFC 3161エンドポイントがある場合の手順。`/sha1` は証明書を指紋で特定するオプション。ファイルとタイムスタンプのダイジェストはそれぞれ `/fd SHA256` と `/td SHA256` を指定する。SignToolが警告を返した場合も作業を停止する。[Microsoftの署名・タイムスタンプ手順](https://learn.microsoft.com/en-us/windows/win32/seccrypto/using-signtool-to-sign-a-file)

```powershell
$CandidateZip = Read-Host '固定済みのWindows候補ZIPのパス'
$Thumbprint = (Read-Host '承認済みコード署名証明書の指紋').Replace(' ', '')
$TimestampUrl = Read-Host '承認済みのRFC 3161 URL'
$SignTool = (Get-Command signtool.exe -CommandType Application -ErrorAction Stop).Source
$ZipHash = (Get-FileHash -LiteralPath $CandidateZip -Algorithm SHA256 -ErrorAction Stop).Hash
if ($ZipHash -ne 'bc7f9ee7842a5852add818a1f4ed2f87757b45f599aedff017043ef7b6189573') {
    throw '入力ZIPが固定済み候補と一致しません。'
}
$Stage = Join-Path (Get-Location) 'aiarc-windows-signing'
New-Item -Path $Stage -ItemType Directory -ErrorAction Stop | Out-Null
Expand-Archive -LiteralPath $CandidateZip -DestinationPath $Stage -ErrorAction Stop
$Exe = Join-Path $Stage 'aiarc.exe'
$Unsigned = (Get-FileHash -LiteralPath $Exe -Algorithm SHA256 -ErrorAction Stop).Hash
if ($Unsigned -ne 'd728e6d3cdeadb0807d639e40b87566e3e162b6a72e84290e35bcff5ea5bf35b') {
    throw '署名前のCLIが固定済み候補と一致しません。'
}

& $SignTool sign /s My /sha1 $Thumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $Exe
if ($LASTEXITCODE -ne 0) { throw 'Authenticode署名またはタイムスタンプを完了できませんでした。' }
& $SignTool verify /pa /all /tw /v $Exe
if ($LASTEXITCODE -ne 0) { throw 'Authenticode検証に失敗したか、警告があります。' }
$Signature = Get-AuthenticodeSignature -LiteralPath $Exe
if ($Signature.Status -ne 'Valid' -or
    $Signature.SignerCertificate.Thumbprint -ne $Thumbprint -or
    -not $Signature.TimeStamperCertificate) {
    throw '署名者、信頼状態、またはタイムスタンプを確認できませんでした。'
}

$Zip = Join-Path $Stage 'aiarc-windows-x86_64-signed.zip'
Compress-Archive -LiteralPath $Exe -DestinationPath $Zip -ErrorAction Stop
$ZipCheck = Join-Path $Stage 'zip-check'
Expand-Archive -LiteralPath $Zip -DestinationPath $ZipCheck -ErrorAction Stop
$ExtractedExe = Join-Path $ZipCheck 'aiarc.exe'
if ((Get-FileHash -LiteralPath $ExtractedExe -Algorithm SHA256).Hash -ne
    (Get-FileHash -LiteralPath $Exe -Algorithm SHA256).Hash) {
    throw '梱包したCLIと署名済みCLIが一致しません。'
}
& $SignTool verify /pa /all /tw /v $ExtractedExe
if ($LASTEXITCODE -ne 0) { throw '梱包後のAuthenticode検証に失敗したか、警告があります。' }
Get-FileHash -LiteralPath $Exe, $Zip -Algorithm SHA256
```

Windows 11の通常の信頼設定で署名者とタイムスタンプを確認し、`--version` と復号・原本照合を再実行する。署名前の候補、正式署名後のCLI、完成したZIPのSHA-256と検証ログを記録する。Windows Viewerも配布する場合は、ViewerのEXEとC ABIのDLLもそれぞれ署名・検証してから梱包する。[Windows Viewerの構成](windows.md)・[Microsoftの署名対象](https://learn.microsoft.com/en-us/windows/win32/seccrypto/using-signtool-to-sign-a-file)
