$ErrorActionPreference = "Stop"
$base = Join-Path $PSScriptRoot "flow"
New-Item -ItemType Directory -Force -Path $base | Out-Null
$voice = New-Object -ComObject SAPI.SpVoice
$voice.Voice = $voice.GetVoices() | Where-Object { $_.GetDescription() -like "*Huihui*" } | Select-Object -First 1
function Write-SyntheticSpeech([string]$name, [string]$speech) {
    $stream = New-Object -ComObject SAPI.SpFileStream
    $stream.Format.Type = 18
    $stream.Open((Join-Path $base "$name.wav"),3,$false)
    try {
        $voice.AudioOutputStream=$stream
        $null = $voice.Speak($speech,0)
    } finally { $stream.Close() }
}
Write-SyntheticSpeech "out" "今天讨论项目交付时间。大家一致决定，产品下周五上线。小王负责周三提交测试报告。"
Write-SyntheticSpeech "mic" "我会在明天下午三点前发出会议通知。预算还没有确认，需要下次开会讨论。"
& "$PSScriptRoot\..\runtime\python.exe" -I "$PSScriptRoot\fixture.py"
if($LASTEXITCODE -ne 0){throw "fixture generation failed"}
