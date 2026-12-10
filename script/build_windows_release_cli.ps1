#Requires -Version 7.4
# Build the Windows x64 CLI and stage the runtime notices needed by package_release_cli.py.
param([Parameter(Mandatory)][string]$WorkDir)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$ProgressPreference = 'SilentlyContinue'
if (!$IsWindows -or [Runtime.InteropServices.RuntimeInformation]::ProcessArchitecture -ne 'X64') {
    throw 'Run this script in x64 PowerShell on Windows.'
}
$source = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
$work = [IO.Path]::GetFullPath($WorkDir, (Get-Location).ProviderPath)
$null = [IO.Directory]::CreateDirectory($work)
if (Get-ChildItem -LiteralPath $work -Force) { throw 'Choose a new or empty Windows build directory.' }

$target = 'x86_64-pc-windows-gnullvm'
$release = '20261202'
$distribution = "llvm-mingw-$release-ucrt-x86_64"
$expected = '89853ceeae5863c9e69b13576d0da910b586aff5b250a3a4c2951cd71b497158'
$archive = Join-Path $work "$distribution.zip"
Invoke-WebRequest -Uri "https://github.com/mstorsjo/llvm-mingw/releases/download/$release/$distribution.zip" -OutFile $archive
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $expected) { throw 'LLVM-MinGW ZIP SHA-256 mismatch.' }
[IO.Compression.ZipFile]::ExtractToDirectory($archive, $work)
$toolchain = Join-Path $work $distribution
$bin = Join-Path $toolchain 'bin'
$build = Join-Path $work 'build'

Push-Location -LiteralPath $source
try {
    # The compiler and the standard library notices must use the same project-pinned release.
    $channel = python -I -c 'import tomllib; print(tomllib.load(open("rust-toolchain.toml", "rb"))["toolchain"]["channel"])'
    $env:RUSTUP_TOOLCHAIN = $channel
    rustup toolchain install $channel --profile minimal --target $target --component rust-docs
    cargo fetch --locked

    $env:PATH = "$bin;$env:PATH"
    $env:CC_x86_64_pc_windows_gnullvm = 'x86_64-w64-mingw32-clang.exe'
    $env:CXX_x86_64_pc_windows_gnullvm = 'x86_64-w64-mingw32-clang++.exe'
    $env:AR_x86_64_pc_windows_gnullvm = 'llvm-ar.exe'
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_LINKER = $env:CC_x86_64_pc_windows_gnullvm
    # aws-lc-sys can use its own locked assembler objects when NASM is unavailable.
    $env:AWS_LC_SYS_PREBUILT_NASM = '1'
    & (Join-Path $bin $env:CC_x86_64_pc_windows_gnullvm) --version
    python -B script/build_release_cli.py --target $target --target-dir $build --remap-root $work --remap-root $env:USERPROFILE
    $cli = Join-Path $work 'aiarc.exe'
    Copy-Item -LiteralPath (Join-Path $build "$target/release/aiarc.exe") -Destination $cli
    python -B script/check_release_paths.py $cli --forbid $source --forbid $work --forbid $env:USERPROFILE --json (Join-Path $work 'path-scan.json')

    $runtime = Join-Path $work 'runtime'
    $licenses = 'x86_64-w64-mingw32/share/mingw32'
    foreach ($name in @('LICENSE.TXT', "$licenses/COPYING", "$licenses/COPYING.MinGW-w64-runtime.txt",
                        "$licenses/COPYING.MinGW-w64.txt", "$licenses/COPYING.winpthreads.txt")) {
        $dest = Join-Path $runtime $name
        $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
        [IO.File]::Copy((Join-Path $toolchain $name), $dest)
    }
} finally {
    Pop-Location
}
