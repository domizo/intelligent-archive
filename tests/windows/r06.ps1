# Run from the freshly extracted offline R06 kit using 64-bit Windows PowerShell.
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$kit = $PSScriptRoot
$src = Join-Path $kit 'src'
$results = Join-Path $kit 'results'
$utf8 = [Text.UTF8Encoding]::new($false)
$triple = 'x86_64-pc-windows-gnullvm'
$receipt = [ordered]@{
    schema_version = 1
    job = 'r06-windows'
    status = 'failed'
    environment = [ordered]@{}
    source_manifest_sha256 = $null
    archive_sha256 = [ordered]@{}
    executable_sha256 = $null
    tests = [ordered]@{}
    steps = @()
    error = $null
    started_utc = [DateTime]::UtcNow.ToString('o')
}

function Get-Sha([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

# All command arguments below are fixed simple tokens. Paths containing spaces
# are passed separately as FileName/WorkingDirectory or resolved via PATH.
function Invoke-Step([string]$Name, [string]$File, [string[]]$Arguments) {
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $File
    $info.Arguments = $Arguments -join ' '
    $info.WorkingDirectory = $src
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = $utf8
    $info.StandardErrorEncoding = $utf8
    $child = [Diagnostics.Process]::new()
    $child.StartInfo = $info
    $step = [ordered]@{name=$Name; command=([IO.Path]::GetFileName($File) + ' ' + $info.Arguments); exit_code=$null}
    $receipt.steps += $step
    Write-Host "Running $($step.command)"
    try {
        if (-not $child.Start()) { throw "Could not start $Name." }
        $stdout = $child.StandardOutput.ReadToEndAsync()
        $stderr = $child.StandardError.ReadToEndAsync()
        $child.WaitForExit()
        $step.exit_code = $child.ExitCode
        $out = $stdout.GetAwaiter().GetResult()
        $err = $stderr.GetAwaiter().GetResult()
        [IO.File]::WriteAllText((Join-Path $results "$Name.stdout.log"), $out, $utf8)
        [IO.File]::WriteAllText((Join-Path $results "$Name.stderr.log"), $err, $utf8)
        if ($step.exit_code -ne 0) {
            $details = ($err -split '\r?\n' | Where-Object { $_ } | Select-Object -Last 3) -join ' '
            throw "$Name exited $($step.exit_code). $details"
        }
    } finally { $child.Dispose() }
}

function Test-NativeHost {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or -not [Environment]::Is64BitProcess) {
        throw 'R06 requires native x64 Windows and a 64-bit PowerShell.'
    }
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($kit))
    $receipt.environment.filesystem = $drive.DriveFormat
    $receipt.environment.drive_type = $drive.DriveType.ToString()
    if ($drive.DriveType -ne [IO.DriveType]::Fixed -or $drive.DriveFormat -ne 'NTFS') {
        throw 'Use a fixed local NTFS drive for the extracted kit.'
    }
    $dir = [IO.DirectoryInfo]::new($kit)
    while ($null -ne $dir) {
        if ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Use a physical local directory.' }
        $dir = $dir.Parent
    }
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class R06Host {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true)]
    public static extern IntPtr GetModuleHandleW(string name);
    [DllImport("kernel32.dll", CharSet=CharSet.Ansi, ExactSpelling=true)]
    public static extern IntPtr GetProcAddress(IntPtr handle, string name);
    [DllImport("kernel32.dll", ExactSpelling=true)]
    public static extern bool IsWow64Process2(IntPtr handle, out ushort processMachine, out ushort nativeMachine);
}
'@
    $ntdll = [R06Host]::GetModuleHandleW('ntdll.dll')
    if ($ntdll -eq [IntPtr]::Zero) { throw 'Native Windows runtime unavailable.' }
    $receipt.environment.wine = [R06Host]::GetProcAddress($ntdll, 'wine_get_version') -ne [IntPtr]::Zero
    [uint16]$processMachine = 0
    [uint16]$nativeMachine = 0
    $self = [Diagnostics.Process]::GetCurrentProcess()
    try { $ok = [R06Host]::IsWow64Process2($self.Handle, [ref]$processMachine, [ref]$nativeMachine) }
    finally { $self.Dispose() }
    $receipt.environment.native_machine = '0x{0:X4}' -f $nativeMachine
    if ($receipt.environment.wine -or -not $ok -or $processMachine -ne 0 -or $nativeMachine -ne 0x8664) {
        throw 'R06 requires a native Windows AMD64 kernel and process.'
    }
    $os = Get-CimInstance Win32_OperatingSystem -Property Caption,Version,BuildNumber
    $receipt.environment.windows_edition = $os.Caption
    $receipt.environment.windows_build = $os.BuildNumber
    $receipt.environment.os_version = $os.Version
    $receipt.environment.powershell = $PSVersionTable.PSVersion.ToString()
}

function Confirm-Tests([string]$Name) {
    $log = [IO.File]::ReadAllText((Join-Path $results "$Name.stdout.log"), $utf8)
    $summaries = [regex]::Matches($log, '(?m)^test result: ok\. (\d+) passed; 0 failed; 0 ignored; 0 measured; 0 filtered out;')
    $groups = @($summaries | ForEach-Object { [int]$_.Groups[1].Value } | Where-Object { $_ -gt 0 } | Sort-Object)
    if (($groups -join ',') -ne '2,2,5,7,8') { throw "$Name did not execute the five expected test suites." }
    $receipt.tests[$Name] = ($groups | Measure-Object -Sum).Sum -as [int]
}

# Results must be a fresh private directory. Do not reuse data from an earlier run.
$null = New-Item -ItemType Directory -Path $results
try {
    Test-NativeHost
    $manifestPath = Join-Path $kit 'source-manifest.json'
    $receipt.source_manifest_sha256 = Get-Sha $manifestPath
    $manifest = [IO.File]::ReadAllText($manifestPath, $utf8) | ConvertFrom-Json
    foreach ($entry in $manifest.files.PSObject.Properties) {
        if ($entry.Name -notmatch '^[A-Za-z0-9_./-]+$' -or $entry.Name -match '(^/|(^|/)\.\.(/|$))') {
            throw 'Invalid source manifest path.'
        }
        if ((Get-Sha (Join-Path $src $entry.Name)) -cne $entry.Value) { throw "Source digest mismatch: $($entry.Name)" }
    }
    foreach ($osName in @('macos', 'linux')) {
        $receipt.archive_sha256[$osName] = Get-Sha (Join-Path $kit "inputs/$osName.aiarc")
    }

    $rust = Join-Path $kit 'toolchain/rust/bin'
    $ccBin = Join-Path $kit 'toolchain/mingw/bin'
    $python = Join-Path $kit 'toolchain/python/python.exe'
    $cargo = Join-Path $rust 'cargo.exe'
    $env:PATH = "$rust;$ccBin;$(Split-Path -Parent $python);$env:SystemRoot\System32;$env:SystemRoot"
    $env:CARGO_HOME = Join-Path $kit 'cargo-home'
    $env:TEMP = Join-Path $kit 'tmp'
    $env:TMP = $env:TEMP
    foreach ($path in @($env:CARGO_HOME, $env:TEMP)) { $null = New-Item -ItemType Directory -Path $path }
    $env:CARGO_TARGET_DIR = Join-Path $src 'target'
    if (Test-Path -LiteralPath $env:CARGO_TARGET_DIR) { throw 'A clean target directory is required.' }
    $env:CARGO_NET_OFFLINE = 'true'
    $env:CARGO_TERM_COLOR = 'never'
    $env:RUSTC = Join-Path $rust 'rustc.exe'
    $env:RUSTDOC = Join-Path $rust 'rustdoc.exe'
    $env:RUSTFMT = Join-Path $rust 'rustfmt.exe'
    $env:CC_x86_64_pc_windows_gnullvm = 'clang.exe'
    $env:AR_x86_64_pc_windows_gnullvm = 'llvm-ar.exe'
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_LINKER = 'clang.exe'
    $env:AIARC_TEST_CLI = $null
    $env:RUSTC_WRAPPER = $null
    $env:RUSTC_WORKSPACE_WRAPPER = $null
    $env:CARGO_BUILD_TARGET = $null
    $env:RUSTFLAGS = $null
    $env:CARGO_ENCODED_RUSTFLAGS = $null

    Invoke-Step 'rustc-version' $env:RUSTC @('-vV')
    $rustInfo = [IO.File]::ReadAllText((Join-Path $results 'rustc-version.stdout.log'), $utf8)
    if (-not ($rustInfo -match "(?m)^host: $triple\r?$" -and $rustInfo -match '(?m)^release: 1\.100\.1\r?$')) {
        throw 'Wrong Rust toolchain host or release.'
    }
    $receipt.environment.rust_host = $triple
    Invoke-Step 'cargo-version' $cargo @('--version')
    Invoke-Step 'clang-version' (Join-Path $ccBin 'clang.exe') @('--version')
    Invoke-Step 'python-version' $python @('--version')

    Invoke-Step 'fmt' $cargo @('fmt','--all','--','--check')
    Invoke-Step 'clippy' $cargo @('clippy','--workspace','--all-targets','--all-features','--locked','--','-D','warnings')
    Invoke-Step 'test-default' $cargo @('test','--workspace','--locked')
    Confirm-Tests 'test-default'
    Invoke-Step 'test-no-default' $cargo @('test','--workspace','--no-default-features','--locked')
    Confirm-Tests 'test-no-default'
    Invoke-Step 'release' $cargo @('build','--workspace','--release','--locked')
    $cli = 'target/release/aiarc.exe'
    Invoke-Step 'create-windows' $python @('tests/exchange.py','create',$cli,'../results/windows.aiarc')
    $receipt.archive_sha256.windows = Get-Sha (Join-Path $results 'windows.aiarc')
    Invoke-Step 'exchange-build' $cargo @('build','--release','--locked','-p','aiarc-cli')
    $receipt.executable_sha256 = Get-Sha (Join-Path $src $cli)
    foreach ($osName in @('macos','linux','windows')) {
        $archive = if ($osName -eq 'windows') { '../results/windows.aiarc' } else { "../inputs/$osName.aiarc" }
        Invoke-Step "verify-$osName" $python @('tests/exchange.py','verify',$cli,$archive)
    }
    $receipt.status = 'passed'
} catch {
    $receipt.error = $_.Exception.Message
    Write-Host "R06 failed: $($receipt.error)"
} finally {
    $receipt.finished_utc = [DateTime]::UtcNow.ToString('o')
    [IO.File]::WriteAllText((Join-Path $results 'receipt.json'), ($receipt | ConvertTo-Json -Depth 6), $utf8)
}
if ($receipt.status -ne 'passed') { exit 1 }
Write-Host 'Windows R06 completed. Return the results ZIP to finish the cross-OS verification.'
exit 0
