$ErrorActionPreference = "Stop"
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    $f=Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319'
    $refs=@('/r:System.Drawing.dll','/r:System.Web.Extensions.dll',"/r:$f\System.Runtime.WindowsRuntime.dll",
        "/r:$f\System.Runtime.InteropServices.WindowsRuntime.dll","/r:$f\System.Runtime.dll")
    foreach ($m in @('Foundation','Graphics','Media','Globalization')) {
        $refs+="/r:$env:SystemRoot\System32\WinMetadata\Windows.$m.winmd"
    }
    & "$f\csc.exe" /nologo /codepage:65001 /optimize+ /platform:x64 /target:exe @refs /out:bin\FrameWords.exe src\FrameWords.cs
    if ($LASTEXITCODE -ne 0) {throw "FrameWords build failed"}
} finally {Pop-Location}
