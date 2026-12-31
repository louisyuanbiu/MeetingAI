#requires -Version 7.4
# Use a clean Windows x64 build, including setup-runtime.ps1. See INSTALL.md.
param(
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][string]$MediaDir,
    [Parameter(Mandatory)][string]$LlamaZip,
    [string]$StageDir,
    [string]$BuildDir = (Split-Path -Parent $PSScriptRoot),
    [string]$ModelDir = (Join-Path $BuildDir 'models')
)
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$outputPath = [IO.Path]::GetFullPath($Output)
$app = Join-Path $outputPath 'MeetingAI'
$zipPath = Join-Path $outputPath 'MeetingAI-Lite-Windows-x64.zip'
if ((Test-Path -LiteralPath $app) -or (Test-Path -LiteralPath $zipPath)) {
    throw "Use a new output directory to avoid including old files."
}

function Copy-PortableFile([string]$Source, [string]$Name, [string]$Digest) {
    $file = Get-Item -LiteralPath $Source -Force
    if ($file.PSIsContainer -or $file.LinkType -eq 'SymbolicLink') { throw "Expected file: $Source" }
    if ($Digest -and (Get-FileHash -LiteralPath $Source).Hash -ne $Digest) {
        throw "Unexpected SHA256 for $Source"
    }
    $dest = Join-Path $app $Name
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest)) | Out-Null
    [IO.File]::Copy($file.FullName, $dest)
}

# Never copy the project root, an installed user's bin/ or any recording directory.
foreach ($name in 'MeetingAI.exe','LexiconManager.exe','FrameWords.exe','NAudio.Core.dll',
                  'NAudio.Wasapi.dll','WebView2Loader.dll','Microsoft.Web.WebView2.Core.dll',
                  'Microsoft.Web.WebView2.WinForms.dll','WebView2-LICENSE.txt','WebView2-NOTICE.txt') {
    Copy-PortableFile "$BuildDir\bin\$name" "bin\$name"
}
Copy-PortableFile "$MediaDir\ffmpeg.exe" 'bin\ffmpeg.exe'
Copy-PortableFile "$MediaDir\FFmpeg-GPL.txt" 'licenses\FFmpeg-GPL.txt'
Copy-Item -LiteralPath "$MediaDir\FFmpeg-source.tar.xz" -Destination $outputPath
foreach ($notice in Get-ChildItem -LiteralPath "$PSScriptRoot\portable-notices" -File) {
    Copy-PortableFile $notice.FullName "licenses\$($notice.Name)"
}
foreach ($name in 'LICENSE','README.md','INSTALL.md') { Copy-PortableFile "$project\$name" $name }
Copy-PortableFile "$PSScriptRoot\portable-readme.txt" '使用说明.txt'
Copy-PortableFile "$project\专业词库.example.tsv" '专业词库.tsv'
$scripts = git -C $project ls-files -- 'src/*.py' 'src/library_index.html' 'src/playback_seek.js'
if ($LASTEXITCODE -or !$scripts) { throw 'Run in the MeetingAI Git checkout.' }
foreach ($script in $scripts) { Copy-PortableFile "$project\$script" $script }

$runtime = (Resolve-Path -LiteralPath "$BuildDir\runtime").Path
foreach ($file in Get-ChildItem -LiteralPath $runtime -File -Recurse) {
    $rel = [IO.Path]::GetRelativePath($runtime, $file.FullName)
    if ($rel -match '(^|\\)(__pycache__|tests?|Tools\\test)(\\|$)|\.(pyc|whl|pdb)$') { continue }
    if ($rel -match '^Lib\\site-packages\\(bin|Scripts|share|imageio_ffmpeg[^\\]*)(\\|$)') { continue }
    if ($rel -match '^Lib\\site-packages\\[^\\]+\.dist-info\\(RECORD|direct_url\.json)$') { continue }
    Copy-PortableFile $file.FullName "runtime\$rel"
}
if ((Get-FileHash -LiteralPath $LlamaZip).Hash -ne 'BCB60AFC6F5D6EF4BB534FC150429D91862A2D1596AA6A7994A03464664593B8') {
    throw 'Expected llama-b13710-bin-win-cpu-x64.zip'
}
[IO.Directory]::CreateDirectory("$app\llama") | Out-Null
$archive = [IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $LlamaZip).Path)
try {
    foreach ($entry in $archive.Entries) {
        if ($entry.Name -match '^(ggml(-base|-cpu-[\w-]+)?|libomp|llama(-common|-completion-impl)?|mtmd)\.dll$|^llama-completion\.exe$|^LICENSE-LLVM-OpenMP$') {
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, "$app\llama\$($entry.Name)")
        }
    }
} finally { $archive.Dispose() }

$modelFiles = @{
    'model.int8.onnx'='C71F0CE00BEC95B07744E116345E33D8CBBE08CEF896382CF907BF4B51A2CD51'
    'tokens.txt'='F449EB28DC567533D7FA59BE34E2ABCA8784F771850C78A47FB731A31429A1DC'
    'silero_vad.onnx'='9E2449E1087496D8D4CABA907F23E0BD3F78D91FA552479BB9C23AC09CBB1FD6'
    'sherpa-onnx-pyannote-segmentation-3-0\model.onnx'='220AD67CA923BEF2FA91F2390C786097BF305BCEB5E261D4AF67B38E938E1079'
    '3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx'='F1EE61BE04000B50392A63442E5DD9FEAEA7E81DDDD494D3647CF1C3D88A1498'
}
foreach ($key in $modelFiles.Keys) { Copy-PortableFile "$ModelDir\$key" "models\$key" $modelFiles[$key] }
foreach ($name in 'LICENSE','README.md') {
    $key = "sherpa-onnx-pyannote-segmentation-3-0\$name"
    Copy-PortableFile "$ModelDir\$key" "models\$key"
}
$compiler = "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $compiler /nologo /codepage:65001 /optimize+ /platform:x64 /target:winexe /r:System.Windows.Forms.dll "/out:$app\MeetingAI.exe" "/win32icon:$BuildDir\bin\MeetingAI.ico" "$PSScriptRoot\PortableLauncher.cs"
if ($LASTEXITCODE) { throw 'Launcher build failed' }
& $compiler /nologo /codepage:65001 /optimize+ /platform:x64 /target:winexe /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Net.Http.dll "/out:$app\下载本地纪要模型.exe" "/win32icon:$BuildDir\bin\MeetingAI.ico" "$PSScriptRoot\ModelDownload.cs"
if ($LASTEXITCODE) { throw 'Model downloader build failed' }
$test = Start-Process -FilePath "$app\MeetingAI.exe" -ArgumentList '--check' -WindowStyle Hidden -Wait -PassThru
if ($test.ExitCode) { throw 'Portable launcher check failed' }
& "$app\runtime\python.exe" -I -B -X utf8 -c 'import numpy, onnxruntime, sherpa_onnx, pipeline, minutes; assert not minutes.MODEL.is_file() and minutes.EXE.is_file()'
if ($LASTEXITCODE) { throw 'Portable runtime check failed' }
if ($StageDir) {
    # Build the same ZIP as the release workflow, and keep its runtime input outside the app.
    $stage = [IO.Path]::GetFullPath($StageDir)
    if ($stage -eq $app -or $stage.StartsWith("$app\", [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Choose a staging directory outside MeetingAI'
    }
    [IO.Directory]::CreateDirectory($stage) | Out-Null
    $core = Join-Path $stage 'runtime.zip'
    & "$app\runtime\python.exe" -I -B -X utf8 "$PSScriptRoot\assemble-portable.py" $core $zipPath --stage-from $app --models "$app\models"
    if ($LASTEXITCODE) { throw 'Lite ZIP assembly failed' }
} else {
    [IO.Compression.ZipFile]::CreateFromDirectory($app, $zipPath, [IO.Compression.CompressionLevel]::Fastest, $true, [Text.Encoding]::UTF8)
}
if ((Get-Item -LiteralPath $zipPath).Length -ge 2GB) { throw 'ZIP exceeds GitHub Release size limit' }
Get-FileHash -LiteralPath $zipPath,"$outputPath\FFmpeg-source.tar.xz" | ForEach-Object {
    "$($_.Hash.ToLowerInvariant())  $([IO.Path]::GetFileName($_.Path))"
} | Set-Content -LiteralPath "$outputPath\SHA256SUMS.txt" -Encoding ascii
Add-Content -LiteralPath "$outputPath\SHA256SUMS.txt" -Encoding ascii -Value 'b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897  Qwen3-1.7B-Q4_K_M.gguf'
Get-Content -LiteralPath "$outputPath\SHA256SUMS.txt"
