$ErrorActionPreference = "Stop"
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    $framework = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319'
    $refs = @('/r:System.Drawing.dll','/r:System.Windows.Forms.dll',"/r:$framework\netstandard.dll",
        "/r:$framework\WPF\UIAutomationClient.dll","/r:$framework\WPF\UIAutomationTypes.dll",
        "/r:$framework\WPF\WindowsBase.dll",'/r:bin\NAudio.Core.dll','/r:bin\NAudio.Wasapi.dll')
    $files = @('src\Capture.cs','src\ProcessAudio.cs','src\ZoomAudio.cs','src\ZoomWindow.cs','src\MeetingApp.cs',
        'src\ZoomMute.cs','src\ZoomMuteLabel.cs','tests\LiveMuteCheck.cs')
    & "$framework\csc.exe" /nologo /codepage:65001 /optimize+ /platform:x64 /target:winexe @refs /define:MEETINGAI_LIVE_CHECK /out:bin\MeetingAIMuteCheck.exe /win32manifest:src\app.manifest @files
    if ($LASTEXITCODE -ne 0) {throw "Live mute test build failed"}
} finally {Pop-Location}
