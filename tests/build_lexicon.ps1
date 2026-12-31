$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $framework = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319'
    $compiler = Join-Path $framework 'csc.exe'
    $target = Join-Path (Get-Location) 'bin\LexiconManager.exe'
    $options = @('/nologo','/codepage:65001','/platform:x64','/target:winexe','/optimize+',"/out:$target",
        '/r:System.Drawing.dll','/r:System.Windows.Forms.dll','/r:System.Web.Extensions.dll',
        '/win32manifest:src\app.manifest','/win32icon:bin\MeetingAI.ico')
    & $compiler @options src\Design.cs src\LexiconManager.cs
    if ($LASTEXITCODE -ne 0) { throw 'LexiconManager compilation failed.' }
    # Synthetic data only. /check bypasses Application.Run and the learning service.
    $check = Start-Process -FilePath $target -ArgumentList '/check' -WindowStyle Hidden -PassThru -Wait
    if ($check.ExitCode -ne 0) { throw 'LexiconManager offline checks failed.' }
    Write-Output 'LexiconManager build and offline checks passed.'
} finally {
    Pop-Location
}
