param([ValidatePattern("^[a-zA-Z0-9]+$")][string]$Name="LiveScope")
$ErrorActionPreference = "Stop"
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    $f = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319'
    $refs = @('/r:System.Drawing.dll','/r:System.Windows.Forms.dll',"/r:$f\netstandard.dll",
        "/r:$f\WPF\UIAutomationClient.dll","/r:$f\WPF\UIAutomationTypes.dll","/r:$f\WPF\WindowsBase.dll",
        '/r:bin\NAudio.Core.dll','/r:bin\NAudio.Wasapi.dll',
        "/r:$f\System.Runtime.WindowsRuntime.dll","/r:$f\System.Runtime.InteropServices.WindowsRuntime.dll",
        "/r:$f\System.Runtime.dll","/r:$env:SystemRoot\System32\WinMetadata\Windows.Foundation.winmd",
        "/r:$env:SystemRoot\System32\WinMetadata\Windows.Graphics.winmd")
    foreach ($m in @('Media','Globalization','Storage')) {$refs+="/r:$env:SystemRoot\System32\WinMetadata\Windows.$m.winmd"}
    $files = @('src\TencentMic.cs','src\FeishuMic.cs','src\Capture.cs','src\ProcessAudio.cs','src\ZoomAudio.cs','src\ZoomWindow.cs','src\MeetingApp.cs',
        'src\ZoomMute.cs','src\ZoomMuteLabel.cs','src\WindowCapture.cs','tests\LiveScope.cs')
    & "$f\csc.exe" /nologo /codepage:65001 /optimize+ /platform:x64 /target:exe @refs /define:MEETINGAI_LIVE_CHECK,MEETINGAI_VISUAL_MIC "/out:bin\$Name.exe" /win32manifest:src\app.manifest @files
    if ($LASTEXITCODE -ne 0) {throw "LiveScope build failed"}
} finally {Pop-Location}
