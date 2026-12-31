#requires -Version 7.4
# Run only on a trusted build. Use a separate, local, synthetic library.
param([Parameter(Mandatory)][string]$Zip)
$ErrorActionPreference = 'Stop'
$archive = (Resolve-Path -LiteralPath $Zip).Path
$testroot = [IO.Directory]::CreateTempSubdirectory('MeetingAI-便携 验证-').FullName
"Test folder: $testroot"
Copy-Item -LiteralPath "$PSScriptRoot\Fixture.ps1" -Destination $testroot
& "$testroot\Fixture.ps1"
$extracted="$testroot\MeetingAI"
$public="$extracted\录音记录\2026-12-31_09-30-00"
$synth="$public\会议数据"
$back="$extracted\bin\meetingai-backend.exe"
$ffmpeg="$extracted\bin\ffmpeg.exe"
$oldPath = $env:Path
function Test-Exe([string]$Path) {
    $proc=Start-Process -FilePath $Path -ArgumentList '--check' -WindowStyle Hidden -Wait -PassThru
    if ($proc.ExitCode){throw "Check $Path failed"}
    "Check $Path OK"
}
function Show-Status {
    foreach ($name in 'asr.txt','state.txt','summary-source.txt','minutes.txt','media-warning.txt') {
       if(Test-Path -LiteralPath "$synth\$name"){ $name + ' ' + (Get-Content "$synth\$name" -TotalCount 1) }
    }
    Get-ChildItem -LiteralPath $public -File |Format-Table Name,Length
}

try {
    $env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
    [IO.Compression.ZipFile]::ExtractToDirectory($archive,$testroot)
    $clean=Get-ChildItem $extracted -File -Recurse -Force
    if($clean | Where-Object {$_.Name -match '\.(gguf|onnx|pyd|py|pyc|wav|mkv|m4a|mp4|sqlite3|log)$|python|sherpa-onnx-c-api|onnxruntime\.dll|llama\.dll'}){throw 'Unexpected file'}
    "Clean files $($clean.Count), total bytes $(($clean|Measure-Object Length -Sum).Sum)"
    Test-Exe "$extracted\MeetingAI.exe"
    & $back --version
    if ($LASTEXITCODE) {throw 'Backend'}
    [IO.Directory]::CreateDirectory("$synth\audio")|Out-Null
    $settings=@{'.layout-v1'='MeetingAI/1';'session.txt'='2026-12-31 09:30:00';'summary-mode.txt'='local';'duration.txt'='00:00:28';'audio-mode.txt'='zoom';'video-mode.txt'='zoom';'audio\000000.ready'='';'STOP'=''}
    foreach($name in $settings.Keys){[IO.File]::WriteAllText("$synth\$name",$settings[$name])}
    Copy-Item -LiteralPath "$testroot\flow\000000.mic.wav","$testroot\flow\000000.out.wav" -Destination "$synth\audio"
    & $ffmpeg -hide_banner -loglevel error -f lavfi -i testsrc2=size=640x360:rate=10 -t 28 -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p -g 20 -an "$synth\screen.mkv"
    if ($LASTEXITCODE){throw 'Fixture video'}
    & $back pipeline "$synth" --follow
    $rc=$LASTEXITCODE
    Show-Status
    if($rc -or (Get-Content "$synth\state.txt") -ne 'recorded'){throw 'Recording failed'}
    & $ffmpeg -v error -xerror -i "$public\会议录像.mp4" -map 0:v:0 -map 0:a:0 -f null -
    if ($LASTEXITCODE) { throw 'Decode video' }
    & $ffmpeg -v error -xerror -i "$public\会议录音.m4a" -map 0:a:0 -f null -
    if ($LASTEXITCODE) { throw 'Decode audio' }
    if(!(Test-Path "$extracted\录音记录\会议纪要总览.html") -or (Get-Content -Raw "$public\会议纪要.html") -notmatch '会议录像.mp4'){throw 'report links'}
    'Recorder pass'
} finally {
    $env:Path = $oldPath
}
