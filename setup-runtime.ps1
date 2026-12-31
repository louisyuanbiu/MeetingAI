#requires -Version 7.4
param(
    [string]$Python,
    [switch]$WithASR
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Get-VerifiedFile([string]$Url, [string]$Destination, [string]$SHA256) {
    $exists = Test-Path -LiteralPath $Destination
    $file = if ($exists) { $Destination } else { "$Destination.$PID.part" }
    try {
        if (!$exists) {
            Write-Host "Downloading $Destination"
            Invoke-WebRequest -Uri $Url -OutFile $file -ConnectionTimeoutSeconds 30 -OperationTimeoutSeconds 120
        }
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $SHA256) {
            throw "SHA256 mismatch for $Destination. Check the file and its version."
        }
        if (!$exists) { Move-Item -LiteralPath $file -Destination $Destination }
    } finally {
        if (!$exists -and (Test-Path -LiteralPath $file)) { Remove-Item -LiteralPath $file }
    }
}

Push-Location $PSScriptRoot
try {
    New-Item -ItemType Directory -Path bin, packages -Force | Out-Null
    if (!(Test-Path -LiteralPath 'runtime')) {
        $launcher = if ($Python) { $Python } else { 'py' }
        $options = if ($Python) { @() } else { @('-3.12') }
        & $launcher @options -I -c "import sys, struct, pip; assert sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8"
        if ($LASTEXITCODE) { throw 'Install Python 3.12 x64 with pip, or specify -Python <path-to-python.exe>.' }

        $zip = 'packages\python-3.12.10-embed-amd64.zip'
        Get-VerifiedFile 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip' $zip '4ACBED6DD1C744B0376E3B1CF57CE906F9DC9E95E68824584C8099A63025A3C3'
        $stage = Join-Path 'packages' ("runtime-" + [guid]::NewGuid().ToString('N'))
        Expand-Archive -LiteralPath $zip -DestinationPath $stage
        Set-Content -LiteralPath "$stage\python312._pth" -Encoding ascii -Value @(
            'python312.zip', '.', 'Lib\site-packages', '..\src', 'import site'
        )
        & $launcher @options -I -m pip install --only-binary=:all: --require-hashes --target "$stage\Lib\site-packages" -r requirements.txt
        if ($LASTEXITCODE) { throw "pip install failed. Incomplete installation left in $stage." }
        & "$stage\python.exe" -I -c "import numpy, sherpa_onnx, onnxruntime"
        if ($LASTEXITCODE) { throw "Runtime check failed in $stage." }
        Move-Item -LiteralPath $stage -Destination 'runtime'
    }

    if (!(Test-Path -LiteralPath 'bin\ffmpeg.exe')) {
        $ffmpeg = 'runtime\Lib\site-packages\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v7.1.exe'
        if ((Get-FileHash -LiteralPath $ffmpeg).Hash -ne '2CE797A0F88D7F067180338FB227F7B1928EA727BD9A4D7A1D022F7C52AF71A3') {
            throw 'Unexpected FFmpeg binary. Check imageio-ffmpeg 0.6.0.'
        }
        Copy-Item -LiteralPath $ffmpeg -Destination 'bin\ffmpeg.exe'
    }
    & .\runtime\python.exe -I -X utf8 -c "import numpy, sherpa_onnx, onnxruntime, transcribe, report"
    if ($LASTEXITCODE) { throw 'Check runtime\python312._pth and the installed packages.' }

    if ($WithASR) {
        New-Item -ItemType Directory -Path models -Force | Out-Null
        $voice = 'https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main'
        Get-VerifiedFile "$voice/model.int8.onnx" 'models\model.int8.onnx' 'C71F0CE00BEC95B07744E116345E33D8CBBE08CEF896382CF907BF4B51A2CD51'
        Get-VerifiedFile "$voice/tokens.txt" 'models\tokens.txt' 'F449EB28DC567533D7FA59BE34E2ABCA8784F771850C78A47FB731A31429A1DC'
        Get-VerifiedFile 'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx' 'models\silero_vad.onnx' '9E2449E1087496D8D4CABA907F23E0BD3F78D91FA552479BB9C23AC09CBB1FD6'
    }
    Write-Host 'Runtime checks passed.'
} finally {
    Pop-Location
}
