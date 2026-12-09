# Offline Phase 1 acceptance checks. Run with Windows PowerShell 5.1 or newer.
# The extracted kit must be in a new directory controlled by the current user.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$kit = $PSScriptRoot
$results = Join-Path $kit 'results'
$workName = 'work-' + [Guid]::NewGuid().ToString('N')
$work = Join-Path $kit $workName
$utf8 = [Text.UTF8Encoding]::new($false)
$receipt = [ordered]@{
    schema_version = 1; status = 'failed'; environment = [ordered]@{}
    archive_sha256 = [ordered]@{}; executable_sha256 = [ordered]@{}; tests = [ordered]@{}
    checks = @(); error = $null
}
$ownsResults = $false
$oldTemp = $env:TEMP
$oldTmp = $env:TMP
$oldCli = $env:AIARC_TEST_CLI

function Complete-Check([string]$Name) {
    $receipt.checks += $Name
    Write-Host "PASS $Name"
}

function Assert-OrdinaryAncestors([string]$Path) {
    $directory = [IO.DirectoryInfo]::new([IO.Path]::GetFullPath($Path))
    while ($null -ne $directory) {
        if (-not $directory.Exists -or ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'The kit must be in an existing physical directory without reparse points.'
        }
        $directory = $directory.Parent
    }
}

function Get-Sha([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

# Child arguments are fixed plain tokens or generated names relative to the kit.
# FileName and WorkingDirectory are separate fields, so the kit's path may contain spaces.
function Start-Tool([string]$File, [string[]]$Arguments, [string]$Label) {
    foreach ($argValue in $Arguments) {
        if ($argValue -notmatch '^[A-Za-z0-9_./=:-]+$') { throw 'Invalid internal test argument.' }
    }
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $File
    $info.WorkingDirectory = $kit
    $info.Arguments = $Arguments -join ' '
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = $utf8
    $info.StandardErrorEncoding = $utf8
    $child = [Diagnostics.Process]::new()
    $child.StartInfo = $info
    if (-not $child.Start()) { throw "Could not start $Label." }
    return [pscustomobject]@{
        Process = $child; Label = $Label
        Output = $child.StandardOutput.ReadToEndAsync()
        Errors = $child.StandardError.ReadToEndAsync()
    }
}

function Finish-Tool($Job) {
    try {
        if (-not $Job.Process.WaitForExit(180000)) {
            $Job.Process.Kill()
            $Job.Process.WaitForExit()
            throw "Timed out during $($Job.Label)."
        }
        [IO.File]::WriteAllText((Join-Path $results "$($Job.Label).stdout.log"), $Job.Output.GetAwaiter().GetResult(), $utf8)
        [IO.File]::WriteAllText((Join-Path $results "$($Job.Label).stderr.log"), $Job.Errors.GetAwaiter().GetResult(), $utf8)
        return $Job.Process.ExitCode
    } finally {
        $Job.Process.Dispose()
    }
}

function Invoke-Checked([string]$File, [string[]]$Arguments, [string]$Label, [int]$Expected = 0) {
    $code = Finish-Tool (Start-Tool $File $Arguments $Label)
    if ($code -ne $Expected) { throw "$Label returned $code (expected $Expected). See the command logs." }
}

function Test-NativeEnvironment {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or -not [Environment]::Is64BitProcess) {
        throw 'This check needs a 64-bit PowerShell process on native x64 Windows.'
    }
    if ($kit -notmatch '^[A-Za-z]:\\') { throw 'Use a local Windows drive-letter path.' }
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($kit))
    $receipt.environment.filesystem = $drive.DriveFormat
    $receipt.environment.drive_type = $drive.DriveType.ToString()
    if ($drive.DriveType -ne [IO.DriveType]::Fixed -or $drive.DriveFormat -ne 'NTFS') {
        throw 'Extract the kit into a user-owned directory on a fixed local NTFS volume.'
    }
    if (-not ('AiarcHostCheck' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class AiarcHostCheck {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true)]
    public static extern IntPtr GetModuleHandleW(string name);
    [DllImport("kernel32.dll", CharSet=CharSet.Ansi, ExactSpelling=true)]
    public static extern IntPtr GetProcAddress(IntPtr module, string name);
    [DllImport("kernel32.dll", ExactSpelling=true, SetLastError=true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool IsWow64Process2(IntPtr process, out ushort processMachine, out ushort nativeMachine);
}
'@
    }
    $ntdll = [AiarcHostCheck]::GetModuleHandleW('ntdll.dll')
    if ($ntdll -eq [IntPtr]::Zero) { throw 'Cannot identify the NT runtime.' }
    $receipt.environment.wine = [AiarcHostCheck]::GetProcAddress($ntdll, 'wine_get_version') -ne [IntPtr]::Zero
    if ($receipt.environment.wine) { throw 'Wine cannot provide native Windows acceptance evidence.' }
    [uint16]$processMachine = 0
    [uint16]$nativeMachine = 0
    $self = [Diagnostics.Process]::GetCurrentProcess()
    try {
        $ok = [AiarcHostCheck]::IsWow64Process2($self.Handle, [ref]$processMachine, [ref]$nativeMachine)
    } finally { $self.Dispose() }
    $receipt.environment.native_machine = '0x{0:X4}' -f $nativeMachine
    if (-not $ok -or $nativeMachine -ne 0x8664 -or $processMachine -ne 0) {
        throw 'The Windows kernel and PowerShell process must both be x64.'
    }
    $receipt.environment.architecture = 'AMD64'
    # Win32_OperatingSystem reports the kernel build independently of a process manifest.
    $os = Get-CimInstance -ClassName Win32_OperatingSystem -Property Caption,Version,BuildNumber
    $receipt.environment.os_version = $os.Version
    $receipt.environment.windows_edition = $os.Caption
    $receipt.environment.windows_build = $os.BuildNumber
    $receipt.environment.powershell = $PSVersionTable.PSVersion.ToString()
    Complete-Check 'native-windows-x64-ntfs'
}

function Assert-Tree([string]$Directory) {
    Assert-OrdinaryAncestors $Directory
    $root = [IO.DirectoryInfo]::new($Directory)
    $pending = [Collections.Generic.Stack[IO.DirectoryInfo]]::new()
    $pending.Push($root)
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    while ($pending.Count -gt 0) {
        foreach ($entry in $pending.Pop().EnumerateFileSystemInfos()) {
            $name = $entry.FullName.Substring($root.FullName.Length + 1).Replace('\', '/')
            if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -or -not $expected.ContainsKey($name) -or -not $seen.Add($name)) {
                throw "Unexpected entry or reparse point in restored tree: $name"
            }
            $spec = $expected[$name]
            if ($entry -is [IO.DirectoryInfo]) {
                if ($null -ne $spec) { throw "Unexpected directory: $name" }
                $pending.Push($entry)
            } elseif ($null -eq $spec -or $entry.Length -ne $spec.size -or (Get-Sha $entry.FullName) -cne $spec.sha256) {
                throw "File size or SHA256 mismatch: $name"
            }
        }
    }
    if ($seen.Count -ne $expected.Count) { throw 'Missing paths in tree.' }
}

function Assert-Archive([string]$RelativePath, [string]$Label) {
    $dest = "$workName/restore-$Label"
    Invoke-Checked $cli @('verify', $RelativePath, '--full', '--json') "$Label-verify"
    Invoke-Checked $cli @('extract', $RelativePath, '--output', $dest, '--json') "$Label-extract"
    Assert-Tree (Join-Path $kit $dest)
}

function Invoke-Race([string[]]$Arguments, [string]$Label) {
    $first = Start-Tool $cli $Arguments "$Label-A"
    try { $second = Start-Tool $cli $Arguments "$Label-B" }
    finally { $codeA = Finish-Tool $first }
    $codeB = Finish-Tool $second
    if (($codeA -eq 0 -and $codeB -eq 7) -or ($codeA -eq 7 -and $codeB -eq 0)) { return }
    throw "$Label exit codes were $codeA and $codeB; expected exactly one success and one conflict."
}

try {
    $kit = [IO.Path]::GetFullPath($kit)
    Assert-OrdinaryAncestors $kit
    # Publish a new empty results directory without ever writing into an older run.
    $null = New-Item -ItemType Directory -Path $work -ErrorAction Stop
    $newResults = Join-Path $work 'new-results'
    $null = New-Item -ItemType Directory -Path $newResults
    [IO.Directory]::Move($newResults, $results)
    $ownsResults = $true
    $temp = Join-Path $work 'temp'
    $null = New-Item -ItemType Directory -Path $temp
    $env:TEMP = $temp
    $env:TMP = $temp
    Test-NativeEnvironment
    $cli = Join-Path $kit 'bin/aiarc.exe'
    $env:AIARC_TEST_CLI = $cli
    $receipt.executable_sha256['aiarc.exe'] = Get-Sha $cli
    $manifest = [IO.File]::ReadAllText((Join-Path $kit 'reference-manifest.json'), $utf8) | ConvertFrom-Json
    if ($manifest.schema_version -ne 1 -or $manifest.files.Count -ne 4 -or $manifest.directories.Count -ne 2) {
        throw 'Unexpected exchange manifest.'
    }
    $expected = [Collections.Generic.Dictionary[string,object]]::new([StringComparer]::Ordinal)
    $total = 0
    foreach ($file in $manifest.files) {
        $expected.Add($file.path, $file)
        $total += $file.size
    }
    foreach ($dir in $manifest.directories) { $expected.Add($dir, $null) }
    if ($total -ne 2097196) { throw 'Unexpected exchange data size.' }
    Assert-Tree (Join-Path $kit 'reference')
    Complete-Check 'reference'

    $suites = [ordered]@{'core-unit'=2; 'core-filesystem'=5; 'core-reader'=7; 'format-wire'=8; 'cli-contract'=2}
    foreach ($name in $suites.Keys) {
        $n = $suites[$name]
        $testExe = Join-Path $kit "bin/tests/$name.exe"
        $receipt.executable_sha256["$name.exe"] = Get-Sha $testExe
        Invoke-Checked $testExe @('--test-threads=1') $name
        $report = [IO.File]::ReadAllText((Join-Path $results "$name.stdout.log"), $utf8)
        if ($report -notmatch "test result: ok\. $n passed; 0 failed; 0 ignored; 0 measured; 0 filtered out") {
            throw "Rust suite $name did not run all $n expected tests."
        }
        $receipt.tests[$name] = $n
    }
    Complete-Check 'rust-suites'
    foreach ($source in @('macos','linux')) {
        $relative = "inputs/$source.aiarc"
        $receipt.archive_sha256[$source] = Get-Sha (Join-Path $kit $relative)
        Assert-Archive $relative $source
        Complete-Check "$source-to-windows"
    }
    $win = 'results/windows.aiarc'
    Invoke-Checked $cli @('pack', 'reference', '--output', $win, '--json') 'windows-pack'
    Assert-Archive $win 'windows'
    $receipt.archive_sha256.windows = Get-Sha (Join-Path $kit $win)
    Complete-Check 'windows-self'

    # Both ends of this NTFS junction are dedicated synthetic directories.
    $sourceDir = Join-Path $work 'junction-source'
    $outside = Join-Path $work 'link-target'
    $null = New-Item -ItemType Directory -Path $sourceDir
    $null = New-Item -ItemType Directory -Path $outside
    $keep = Join-Path $outside 'keep'
    [IO.File]::WriteAllBytes($keep, [byte[]](41,42,43))
    $sentinel = Get-Sha $keep
    $link = Join-Path $sourceDir 'junction'
    $null = New-Item -ItemType Junction -Path $link -Target $outside
    if (-not ([IO.File]::GetAttributes($link) -band [IO.FileAttributes]::ReparsePoint)) { throw 'Junction precondition failed.' }
    try {
        Invoke-Checked $cli @('pack', "$workName/junction-source", '--output', "$workName/refused.aiarc", '--json') 'reject-input-junction' 7
        Invoke-Checked $cli @('extract', $win, '--output', "$workName/junction-source/junction/new", '--json') 'reject-output-junction' 7
        if ((Test-Path -LiteralPath (Join-Path $work 'refused.aiarc')) -or
            [IO.Directory]::GetFileSystemEntries($outside).Length -ne 1 -or (Get-Sha $keep) -ne $sentinel) {
            throw 'Junction test changed the sentinel tree or published a rejected archive.'
        }
    } finally { [IO.Directory]::Delete($link, $false) }
    Complete-Check 'junction'

    $race = "$workName/race.aiarc"
    Invoke-Race @('pack', 'reference', '--output', $race, '--json') 'race-pack'
    Assert-Archive $race 'race'
    $raceHash = Get-Sha (Join-Path $kit $race)
    Invoke-Checked $cli @('pack', 'reference', '--output', $race, '--json') 'existing-archive' 7
    if ((Get-Sha (Join-Path $kit $race)) -cne $raceHash) { throw 'Existing archive changed.' }
    Complete-Check 'pack-output-race'

    $target = "$workName/race-extract"
    Invoke-Race @('extract', $win, '--output', $target, '--json') 'race-extract'
    $tree = Join-Path $kit $target
    Assert-Tree $tree
    $saved = Join-Path $tree 'readme'
    [IO.File]::WriteAllText($saved, 'existing file', $utf8)
    $savedHash = Get-Sha $saved
    Invoke-Checked $cli @('extract', $win, '--output', $target, '--json') 'existing-directory' 7
    if ((Get-Sha $saved) -cne $savedHash) { throw 'Existing output file was overwritten.' }
    Complete-Check 'extract-output-race'

    # Add a non-destructive inheritable marker for the owner on a disposable parent.
    $parent = Join-Path $work 'acl'
    $null = New-Item -ItemType Directory -Path $parent
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $inheritance = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    $right = [Security.AccessControl.FileSystemRights]::ReadAttributes
    $ace = [Security.AccessControl.FileSystemAccessRule]::new($sid, $right, $inheritance, 'None', 'Allow')
    $acl = Get-Acl -LiteralPath $parent
    $acl.AddAccessRule($ace)
    Set-Acl -LiteralPath $parent -AclObject $acl
    Invoke-Checked $cli @('extract', $win, '--output', "$workName/acl/restored", '--json') 'acl-extract'
    foreach ($path in @((Join-Path $parent 'restored'), (Join-Path $parent 'restored/data/original'))) {
        $rules = (Get-Acl -LiteralPath $path).GetAccessRules($false, $true, [Security.Principal.SecurityIdentifier])
        if (-not @($rules | Where-Object { $_.IdentityReference -eq $sid -and $_.AccessControlType -eq 'Allow' -and ($_.FileSystemRights -band $right) }).Count) {
            throw 'Restored object does not inherit the tested parent permission.'
        }
    }
    Complete-Check 'inherited-acl'

    # Terminate our own child only after it begins writing its staging file.
    $cancelDir = Join-Path $work 'interrupt'
    $null = New-Item -ItemType Directory -Path $cancelDir
    $noise = [byte[]]::new(1048576)
    $random = [Random]::new(811)
    $stream = [IO.File]::Create((Join-Path $cancelDir 'sample'))
    try {
        for ($i=0; $i -lt 64; $i++) { $random.NextBytes($noise); $stream.Write($noise,0,$noise.Length) }
    } finally { $stream.Dispose() }
    $cancelOutput = Join-Path $work 'interrupt-output'
    $null = New-Item -ItemType Directory -Path $cancelOutput
    $interruption = [ordered]@{
        stage_seen = $false; payload_byte_read = $false; kill_requested = $false
        child_exit = $null; final_published = $null; sentinel_unchanged = $null
    }
    $receipt.interruption = $interruption
    $share = [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete
    $job = Start-Tool $cli @('pack', "$workName/interrupt", '--output', "$workName/interrupt-output/interrupted.aiarc", '--compression', 'high') 'interrupt'
    try {
        $watch = [Diagnostics.Stopwatch]::StartNew()
        while (-not $job.Process.HasExited -and $watch.Elapsed.TotalSeconds -lt 60 -and -not $interruption.payload_byte_read) {
            # NTFS directory entries can retain the original zero length until close.
            # Read a byte past the 64-byte archive header through a live handle.
            foreach ($path in [IO.Directory]::GetFiles($cancelOutput, '.aiarc-pack-*')) {
                $interruption.stage_seen = $true
                try { $probe = [IO.File]::Open($path, 'Open', 'Read', $share) }
                catch [IO.FileNotFoundException] { continue }
                try {
                    $probe.Position = 64
                    if ($probe.ReadByte() -ge 0) {
                        $interruption.payload_byte_read = $true
                        break
                    }
                } finally { $probe.Dispose() }
            }
            if (-not $interruption.payload_byte_read) { Start-Sleep -Milliseconds 5 }
        }
    } finally {
        try {
            if (-not $job.Process.HasExited) {
                $job.Process.Kill()
                $interruption.kill_requested = $true
            }
        } finally {
            $interruption.child_exit = Finish-Tool $job
            $interruption.final_published = Test-Path -LiteralPath (Join-Path $cancelOutput 'interrupted.aiarc')
            $interruption.sentinel_unchanged = (Get-Sha $keep) -ceq $sentinel
        }
    }
    if (-not $interruption.payload_byte_read -or -not $interruption.kill_requested -or $interruption.child_exit -eq 0 -or $interruption.final_published -or -not $interruption.sentinel_unchanged) {
        throw ('Interrupted pack did not meet the no-publication checks: ' + ($interruption | ConvertTo-Json -Compress))
    }
    Complete-Check 'process-interruption'
    $receipt.status = 'passed'
} catch {
    $receipt.error = $_.Exception.Message.Replace($kit, '<kit>')
    Write-Host "FAILED: $($receipt.error)"
} finally {
    $env:TEMP = $oldTemp
    $env:TMP = $oldTmp
    $env:AIARC_TEST_CLI = $oldCli
    if ($ownsResults) {
        $receipt.finished_utc = [DateTime]::UtcNow.ToString('o')
        [IO.File]::WriteAllText((Join-Path $results 'receipt.json'), ($receipt | ConvertTo-Json -Depth 5), $utf8)
        Write-Host 'Diagnostic logs and receipt: results'
    }
}
if ($receipt.status -ne 'passed') { exit 1 }
Write-Host 'Windows checks passed. Return the results directory for reverse exchange verification.'
exit 0
