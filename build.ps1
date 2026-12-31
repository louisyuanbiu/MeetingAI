param([switch]$Test,[switch]$Stage,[switch]$FrontendOnly)
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    $framework = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319'
    $compiler = Join-Path $framework "csc.exe"
    if (-not (Test-Path bin)) { New-Item -ItemType Directory bin | Out-Null }
    if (!$FrontendOnly) {
        if (!(Get-Command cargo -ErrorAction SilentlyContinue)) { throw '请先安装 Rust 及 Windows C/C++ 编译工具。参见 INSTALL.md。' }
        & cargo build --release --locked --manifest-path backend\Cargo.toml
        if ($LASTEXITCODE -ne 0) { throw "Rust backend build failed" }
        $artifacts = if ($env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR } else { 'backend\target' }
        Copy-Item -LiteralPath "$artifacts\release\meetingai-backend.exe" -Destination bin\meetingai-backend.exe -Force
    }
    $common = @('/nologo','/codepage:65001','/optimize+','/platform:x64','/r:System.Drawing.dll','/r:System.Windows.Forms.dll',"/r:$framework\netstandard.dll")
    $mute = @("/r:$framework\WPF\UIAutomationClient.dll","/r:$framework\WPF\UIAutomationTypes.dll",
        "/r:$framework\WPF\WindowsBase.dll",'src\ZoomMute.cs','src\ZoomMuteLabel.cs')
    $audio = $mute + @('/r:bin\NAudio.Core.dll','/r:bin\NAudio.Wasapi.dll','src\Capture.cs','src\ProcessAudio.cs','src\ZoomAudio.cs')
    $window = @('src\MeetingApp.cs','src\ZoomWindow.cs','src\WindowCapture.cs','src\ScreenRecorder.cs',
        "/r:$framework\System.Runtime.WindowsRuntime.dll","/r:$framework\System.Runtime.InteropServices.WindowsRuntime.dll",
        "/r:$framework\System.Runtime.dll","/r:$env:SystemRoot\System32\WinMetadata\Windows.Foundation.winmd",
        "/r:$env:SystemRoot\System32\WinMetadata\Windows.Graphics.winmd")
    $visualMic = @('/define:MEETINGAI_VISUAL_MIC','src\TencentMic.cs','src\FeishuMic.cs')
    foreach ($m in @('Media','Globalization','Storage')) {$visualMic+="/r:$env:SystemRoot\System32\WinMetadata\Windows.$m.winmd"}
    $ui = $window + @('/r:System.Web.Extensions.dll','src\Design.cs','src\Session.cs','src\LivePanel.cs','src\Recorder.cs','src\Reader.cs','/win32manifest:src\app.manifest','/win32icon:bin\MeetingAI.ico')
    & $compiler @common /out:bin\IconBuilder.exe src\Design.cs src\IconBuilder.cs
    if ($LASTEXITCODE -ne 0) {throw "Icon builder compile failed"}
    & .\bin\IconBuilder.exe bin\MeetingAI.ico
    if ($LASTEXITCODE -ne 0) {throw "Icon creation failed"}
    & $compiler @common /target:winexe '/out:模型下载管理器.exe' /win32icon:bin\MeetingAI.ico /r:System.Net.Http.dll /r:System.IO.Compression.dll '/resource:tools\portable-components.txt,components.txt' tools\ModelDownload.cs
    if ($LASTEXITCODE -ne 0) {throw "Model manager compile failed"}
    & .\tests\build_framewords.ps1
    & .\tests\build_lexicon.ps1
    if (!(Test-Path -LiteralPath '专业词库.tsv')) {
        Copy-Item -LiteralPath '专业词库.example.tsv' -Destination '专业词库.tsv'
    }
    & .\tests\setup_naudio.ps1
    & .\tests\setup_webview.ps1
    $viewer = @('/r:bin\Microsoft.Web.WebView2.Core.dll','/r:bin\Microsoft.Web.WebView2.WinForms.dll',
                '/resource:src\playback_seek.js,MeetingAI.PlaybackSeek.js','src\ReportView.cs')
    $target = if ($Stage) {'bin\MeetingAI.next.exe'} else {'bin\MeetingAI.exe'}
    & $compiler @common /target:winexe "/out:$target" @viewer @visualMic @audio @ui src\Program.cs
    if ($LASTEXITCODE -ne 0) {throw "MeetingAI compile failed"}
    if ($Test) {
        & $compiler @common /out:bin\FeishuMicTest.exe src\FeishuMic.cs tests\FeishuMicTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Feishu toolbar test compile failed"}
        & .\tests\build_ocr_test.ps1
        & $compiler @common /out:tests\ZoomMuteLabelTest.exe src\ZoomMuteLabel.cs tests\ZoomMuteLabelTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Mute action test compile failed"}
        & $compiler @common /out:tests\PlatformMuteTest.exe src\ZoomMuteLabel.cs tests\PlatformMuteTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Platform mute test compile failed"}
        & $compiler @common /define:MEETINGAI_WINDOW_FIXTURE /out:bin\PlatformTest.exe /r:bin\NAudio.Core.dll /r:bin\NAudio.Wasapi.dll src\MeetingApp.cs src\ZoomWindow.cs src\ZoomAudio.cs tests\PlatformTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Platform selection test compile failed"}
        & $compiler @common /out:bin\MicGateTest.exe @audio src\MeetingApp.cs src\ZoomWindow.cs tests\MicGateTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Mic privacy test compile failed"}
        & $compiler @common /define:MEETINGAI_WINDOW_FIXTURE /out:tests\ZoomMuteUiaTest.exe @mute src\MeetingApp.cs src\ZoomWindow.cs tests\ZoomMuteUiaTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Zoom mute UIA fixture compile failed"}
        & $compiler @common /out:bin\CaptureTest.exe @audio src\MeetingApp.cs src\ZoomWindow.cs tests\CaptureTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Capture test compile failed"}
        & $compiler @common /out:bin\ProcessAudioTest.exe /r:bin\NAudio.Core.dll /r:bin\NAudio.Wasapi.dll src\ProcessAudio.cs tests\ProcessAudioTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Process audio test compile failed"}
        & $compiler @common /define:MEETINGAI_VIDEO_FIXTURE /out:bin\UITest.exe @ui tests\UITest.cs
        if ($LASTEXITCODE -ne 0) {throw "UI test compile failed"}
        & $compiler @common /define:MEETINGAI_WINDOW_FIXTURE /win32manifest:src\app.manifest /out:tests\WindowTest.exe @window tests\WindowTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Window capture test compile failed"}
        & $compiler @common /define:MEETINGAI_WINDOW_FIXTURE /out:tests\ZoomWindowTest.exe src\MeetingApp.cs src\ZoomWindow.cs tests\ZoomWindowTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Window selection test compile failed"}
        & $compiler @common /define:MEETINGAI_VIDEO_FIXTURE /out:tests\ScreenTest.exe @window tests\ScreenTest.cs
        if ($LASTEXITCODE -ne 0) {throw "Display test compile failed"}
    }
} finally { Pop-Location }
