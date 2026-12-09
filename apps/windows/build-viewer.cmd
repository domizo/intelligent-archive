@echo off
setlocal DisableDelayedExpansion
set "IA_CSC=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%IA_CSC%" (
    echo .NET Framework 4.x x64 compiler is required. 1>&2
    exit /b 1
)
if not exist "%~dp0aiarc_ffi.dll" (
    echo Place the Windows x64 aiarc_ffi.dll next to this script. 1>&2
    exit /b 1
)
"%IA_CSC%" /nologo /target:winexe /platform:x64 /optimize+ /warn:4 /warnaserror+ /codepage:65001 /langversion:5 /out:"%~dp0IntelligentArchive.exe" /reference:System.dll,System.Core.dll,System.Windows.Forms.dll,System.Drawing.dll,System.Runtime.Serialization.dll,System.Xml.dll "%~dp0ArchiveReader.cs" "%~dp0Viewer.cs"
exit /b %errorlevel%
