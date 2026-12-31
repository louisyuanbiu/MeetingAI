# Run with Windows PowerShell 5.1. Uses local synthesized speech, no playback.
param([string] $Folder = (Join-Path $PSScriptRoot "room-demo\2026-12-28_11-30-00"))
$ErrorActionPreference = "Stop"
if (Test-Path -LiteralPath $Folder) { throw "Sample directory already exists" }
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$synthType = [Windows.Media.SpeechSynthesis.SpeechSynthesizer,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
$streamType = [Windows.Media.SpeechSynthesis.SpeechSynthesisStream,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
$async = [System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object { $_.Name -eq "AsTask" -and $_.IsGenericMethod -and $_.GetParameters().Length -eq 1 -and $_.GetGenericArguments().Length -eq 1 } |
    Select-Object -First 1
$toTask = $async.MakeGenericMethod($streamType)
$synth = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::new()
$scriptLines = @(
    @("Huihui", "今天讨论新版本的上线安排。先确认测试报告什么时候能交付。"),
    @("Kangkang", "我负责回归测试。我会在周三下午三点前提交测试报告。"),
    @("Yaoyao", "我负责更新使用手册，周四中午前发给客户。"),
    @("Huihui", "大家一致决定，新版本在下周五正式上线。还有个问题，预算确定了吗？"),
    @("Yaoyao", "预算还没有确认，下次开会再讨论。")
)
$temp = Join-Path $PSScriptRoot ("voices-" + [guid]::NewGuid().ToString("N"))
$null = New-Item -ItemType Directory -Path $temp
$clips = @()
try {
    foreach ($line in $scriptLines) {
        $voice = $synthType::AllVoices | Where-Object DisplayName -eq ("Microsoft " + $line[0]) | Select-Object -First 1
        if (!$voice) { throw ("Missing Windows speech voice " + $line[0]) }
        $synth.Voice = $voice
        $task = $toTask.Invoke($null, @($synth.SynthesizeTextToStreamAsync($line[1])))
        $inputStream = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($task.GetAwaiter().GetResult())
        $path = Join-Path $temp ($clips.Count.ToString() + ".wav")
        $output = [System.IO.File]::OpenWrite($path)
        $clips += $path
        try { $inputStream.CopyTo($output) }
        finally { $output.Dispose(); $inputStream.Dispose() }
    }
    & "$PSScriptRoot\..\runtime\python.exe" -I -X utf8 "$PSScriptRoot\make_room_fixture.py" $Folder @clips
    if ($LASTEXITCODE -ne 0) { throw "Failed to create room fixture" }
} finally {
    $synth.Dispose()
    foreach ($path in $clips) { Remove-Item -LiteralPath $path }
    [System.IO.Directory]::Delete($temp)
}
