# Compile only. Launch bin\OutsideTone.exe separately for an interactive check.
param([switch]$Realtek)
$ErrorActionPreference = "Stop"
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    $framework = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319'
    $refs = @('/r:System.Drawing.dll','/r:System.Windows.Forms.dll',"/r:$framework\netstandard.dll",
        '/r:bin\NAudio.Core.dll','/r:bin\NAudio.Wasapi.dll')
    if($Realtek){$refs+="/define:REALTEK"}
    & "$framework\csc.exe" /nologo /codepage:65001 /optimize+ /platform:x64 /target:winexe @refs /out:bin\OutsideTone.exe /win32manifest:src\app.manifest tests\OutsideTone.cs
    if ($LASTEXITCODE -ne 0) {throw "OutsideTone compile failed"}
} finally {Pop-Location}
