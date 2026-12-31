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
$zipPath = Join-Path $outputPath 'MeetingAI-Mini-Windows-x64.zip'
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
$compiler = "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $compiler /nologo /codepage:65001 /optimize+ /platform:x64 /target:winexe /r:System.Windows.Forms.dll "/out:$app\MeetingAI.exe" "/win32icon:$BuildDir\bin\MeetingAI.ico" "$PSScriptRoot\PortableLauncher.cs"
if ($LASTEXITCODE) { throw 'Launcher build failed' }
& $compiler /nologo /codepage:65001 /optimize+ /platform:x64 /target:winexe /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Net.Http.dll /r:System.IO.Compression.dll "/resource:$PSScriptRoot\portable-components.txt,components.txt" "/out:$app\模型下载管理器.exe" "/win32icon:$BuildDir\bin\MeetingAI.ico" "$PSScriptRoot\ModelDownload.cs"
if ($LASTEXITCODE) { throw 'Model downloader build failed' }
$test = Start-Process -FilePath "$app\MeetingAI.exe" -ArgumentList '--check' -WindowStyle Hidden -Wait -PassThru
if ($test.ExitCode) { throw 'Portable launcher check failed' }
& "$app\runtime\python.exe" -I -B -X utf8 -c 'import numpy, onnxruntime, sherpa_onnx, pipeline, minutes; assert not minutes.MODEL.is_file() and not minutes.EXE.is_file()'
if ($LASTEXITCODE) { throw 'Portable runtime check failed' }
$arguments = @($app, [IO.Path]::GetFullPath($ModelDir), [IO.Path]::GetFullPath($LlamaZip))
if ($StageDir) { $arguments += [IO.Path]::GetFullPath($StageDir) }
& "$app\runtime\python.exe" -I -B -X utf8 "$PSScriptRoot\package-mini.py" @arguments
if ($LASTEXITCODE) { throw 'Mini packaging failed' }
Get-Content -LiteralPath "$outputPath\SHA256SUMS.txt"
