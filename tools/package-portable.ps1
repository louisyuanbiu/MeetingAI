#requires -Version 7.4
# Use a clean Windows x64 build, using build.ps1. See INSTALL.md.
param(
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][string]$MediaDir,
    [Parameter(Mandatory)][string]$ComponentDir,
    [string]$BuildDir = (Split-Path -Parent $PSScriptRoot)
)
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$outputPath = [IO.Path]::GetFullPath($Output)
$app = Join-Path $outputPath 'MeetingAI'
$zipPath = Join-Path $outputPath 'MeetingAI-Rust-Windows-x64.zip'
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
foreach ($name in 'MeetingAI.exe','meetingai-backend.exe','LexiconManager.exe','FrameWords.exe','NAudio.Core.dll',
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

$onnxNotices = @{
    'LICENSE' = '2F07C72751AED99790B8A4869CF2311DF85A860B22DED05FA22803587A48922C'
    'ThirdPartyNotices.txt' = 'E9E90971A8E75A9A8AC0C6412E29C1202D079998389915AA485F46C816C3B4CC'
}
foreach ($name in $onnxNotices.Keys) {
    $file = 'ONNXRuntime-' + [IO.Path]::GetFileNameWithoutExtension($name) + '.txt'
    if (!(Test-Path -LiteralPath "$MediaDir\$file")) {
        Invoke-WebRequest "https://raw.githubusercontent.com/microsoft/onnxruntime/v1.23.2/$name" -OutFile "$MediaDir\$file"
    }
    Copy-PortableFile "$MediaDir\$file" "licenses\$file" $onnxNotices[$name]
}
# Keep the exact license text of the crates selected by Cargo.lock with the executable.
$hostInfo = & rustc -vV
$hostTriple = ($hostInfo | Where-Object { $_.StartsWith("host: ") }).Substring(6)
$metadata = & cargo metadata --locked --manifest-path "$project\backend\Cargo.toml" --filter-platform $hostTriple --format-version 1
if ($LASTEXITCODE) { throw 'Use the same Cargo toolchain as the release build' }
$notices = [Text.StringBuilder]::new()
[void]$notices.AppendLine(($hostInfo -join [Environment]::NewLine))
$rustDoc = Join-Path (& rustc --print sysroot) 'share\doc\rust'
if (Test-Path "$rustDoc\COPYRIGHT-library.html") {
    Copy-PortableFile "$rustDoc\COPYRIGHT-library.html" 'licenses\Rust-standard-library.html'
}
foreach ($crate in ($metadata | ConvertFrom-Json).packages | Sort-Object name,version) {
    if (!$crate.source) { continue }
    $dir = Split-Path -Parent $crate.manifest_path
    [void]$notices.AppendLine("==== $($crate.name) $($crate.version)  $($crate.license) ====")
    [void]$notices.AppendLine($crate.repository)
    $texts = @(Get-ChildItem -LiteralPath $dir -File | Where-Object Name -match '^(LICEN[CS]E|COPYING|NOTICE|UNLICENSE)')
    if (!$texts) { throw "No notices for $($crate.name)" }
    foreach ($file in $texts) { [void]$notices.AppendLine([IO.File]::ReadAllText($file.FullName)) }
}
[IO.File]::WriteAllText("$app\licenses\Rust-dependencies.txt", $notices.ToString())
$compiler = "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $compiler /nologo /codepage:65001 /optimize+ /platform:x64 /target:winexe /r:System.Windows.Forms.dll "/out:$app\MeetingAI.exe" "/win32icon:$BuildDir\bin\MeetingAI.ico" "$PSScriptRoot\PortableLauncher.cs"
if ($LASTEXITCODE) { throw 'Launcher build failed' }
& $compiler /nologo /codepage:65001 /optimize+ /platform:x64 /target:winexe /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Net.Http.dll /r:System.IO.Compression.dll "/resource:$PSScriptRoot\portable-components.txt,components.txt" "/out:$app\模型下载管理器.exe" "/win32icon:$BuildDir\bin\MeetingAI.ico" "$PSScriptRoot\ModelDownload.cs"
if ($LASTEXITCODE) { throw 'Model downloader build failed' }
$test = Start-Process -FilePath "$app\MeetingAI.exe" -ArgumentList '--check' -WindowStyle Hidden -Wait -PassThru
if ($test.ExitCode) { throw 'Portable launcher check failed' }

& "$app\bin\meetingai-backend.exe" --version
if ($LASTEXITCODE) { throw 'Native backend check failed' }
$checks = foreach ($record in (Get-Content -LiteralPath "$PSScriptRoot\portable-components.txt")) {
    if (!$record.StartsWith('@')) { continue }
    $name, $size, $digest = $record.Substring(1).Split(' ')
    $file = Get-Item -LiteralPath (Join-Path $ComponentDir $name)
    if ($file.Length -ne [long]$size -or (Get-FileHash -LiteralPath $file.FullName).Hash -ne $digest) {
        throw "Component verification failed: $name"
    }
    "$digest  $name"
}
if (@($checks).Count -ne 5) { throw "Expected five release components" }
[IO.Compression.ZipFile]::CreateFromDirectory($app, $zipPath, [IO.Compression.CompressionLevel]::Optimal, $true, [Text.Encoding]::UTF8)
$lines = foreach ($path in $zipPath, "$outputPath\FFmpeg-source.tar.xz") {
    "$((Get-FileHash -LiteralPath $path).Hash.ToLowerInvariant())  $([IO.Path]::GetFileName($path))"
}
$lines + $checks | Set-Content -LiteralPath "$outputPath\SHA256SUMS.txt" -Encoding ascii
Get-Content -LiteralPath "$outputPath\SHA256SUMS.txt"
