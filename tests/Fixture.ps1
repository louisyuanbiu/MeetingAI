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
foreach ($name in 'out','mic') {
    $data = [IO.File]::ReadAllBytes((Join-Path $base "$name.wav"))
    $offset = 12
    while ($offset + 8 -le $data.Length -and [Text.Encoding]::ASCII.GetString($data,$offset,4) -ne 'data') {
        $size = [BitConverter]::ToUInt32($data,$offset+4)
        $offset += 8 + $size + ($size % 2)
    }
    if ($offset + 8 -gt $data.Length -or [BitConverter]::ToInt32($data,24) -ne 16000) { throw 'Bad SAPI fixture' }
    $samples = [byte[]]::new(28 * 32000)
    $delay = if ($name -eq 'out') { 1 } else { 13 }
    [Array]::Copy($data,$offset+8,$samples,$delay*32000,[BitConverter]::ToInt32($data,$offset+4))
    $track = [IO.BinaryWriter]::new([IO.File]::Create((Join-Path $base "000000.$name.wav")))
    try {
        $track.Write([Text.Encoding]::ASCII.GetBytes('RIFF'))
        $track.Write([int]($samples.Length+36))
        $track.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt '))
        $track.Write([int]16)
        $track.Write([int16]1)
        $track.Write([int16]1)
        $track.Write([int]16000)
        $track.Write([int]32000)
        $track.Write([int16]2)
        $track.Write([int16]16)
        $track.Write([Text.Encoding]::ASCII.GetBytes('data'))
        $track.Write($samples.Length)
        $track.Write($samples)
    } finally { $track.Dispose() }
}
