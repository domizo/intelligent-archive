@echo off
setlocal DisableDelayedExpansion
set "R06_MEDIA=%~dp0"
set "R06_PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "R06_PS=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
"%R06_PS%" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -Command ^
  "$ErrorActionPreference='Stop'; try {" ^
  "$zip=Join-Path $env:R06_MEDIA 'r06-kit.zip'; $drive=[IO.DriveInfo]::new([IO.Path]::GetPathRoot($env:LOCALAPPDATA)); if ($drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') {throw 'LOCALAPPDATA must be on fixed local NTFS.'};" ^
  "$base=[IO.DirectoryInfo]::new($env:LOCALAPPDATA); while ($null -ne $base) {if ($base.Attributes -band [IO.FileAttributes]::ReparsePoint) {throw 'Use a physical local directory.'}; $base=$base.Parent};" ^
  "Add-Type -AssemblyName System.IO.Compression.FileSystem; $expected='__KIT_SHA256__'; $inputFile=[IO.File]::Open($zip,'Open','Read','Read'); try {" ^
  "Write-Host 'Verifying the offline R06 kit...'; if ((Get-FileHash -InputStream $inputFile -Algorithm SHA256).Hash -ne $expected) {throw 'R06 kit SHA-256 mismatch.'};" ^
  "$name='r6-'+[guid]::NewGuid().ToString('N').Substring(0,12); $work=Join-Path $env:LOCALAPPDATA $name; $null=New-Item -ItemType Directory -Path $work;" ^
  "Write-Host ('Extracting to '+$work); [IO.Compression.ZipFile]::ExtractToDirectory($zip,$work);" ^
  "} finally {$inputFile.Dispose()};" ^
  "$runner=Join-Path $work 'r06.ps1'; Unblock-File -LiteralPath $runner; & $runner; $nativeCode=$LASTEXITCODE;" ^
  "$results=Join-Path $work 'results'; if (-not [IO.File]::Exists((Join-Path $results 'receipt.json'))) {throw 'R06 runner produced no receipt.'};" ^
  "[AppContext]::SetSwitch('Switch.System.IO.Compression.ZipFile.UseBackslash',$false); $output=Join-Path $work ($name+'-results.zip'); $partial=$output+'.partial';" ^
  "[IO.Compression.ZipFile]::CreateFromDirectory($results,$partial,[IO.Compression.CompressionLevel]::Optimal,$true); [IO.File]::Move($partial,$output);" ^
  "Write-Host ('Return this ZIP to the Mac: '+$output); Write-Host ('SHA-256: '+(Get-FileHash -LiteralPath $output).Hash);" ^
  "$explorer=Join-Path $env:SystemRoot 'explorer.exe'; Start-Process -FilePath $explorer -ArgumentList ('/select,'+[char]34+$output+[char]34); exit $nativeCode;" ^
  "} catch {Write-Host $_.Exception.Message; exit 1}"
set "R06_EXIT=%ERRORLEVEL%"
if not "%R06_EXIT%"=="0" pause
exit /b %R06_EXIT%
