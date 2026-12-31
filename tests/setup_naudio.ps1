$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$bin = Join-Path $root 'bin'
$cache = Join-Path $root 'packages'
New-Item -ItemType Directory -Path $bin, $cache -Force | Out-Null
$version = '2.2.1'
$packages = [ordered]@{
    'NAudio.Core'   = '794645DBFD30E4880663D52D9D9224D55C301FA54228FF623C95D572C7887347'
    'NAudio.Wasapi' = 'C8396B8DBAB86A2619EDFD9158BEAF18C21CB86677099B5594950FD8651B9D1A'
}
foreach ($name in $packages.Keys) {
    $id = $name.ToLowerInvariant()
    $archive = Join-Path $cache "$id.zip"
    $source = $archive
    try {
        if (!(Test-Path -LiteralPath $archive)) {
            $source = Join-Path $cache ([System.IO.Path]::GetRandomFileName())
            $url = "https://api.nuget.org/v3-flatcontainer/$id/$version/$id.$version.nupkg"
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $source -TimeoutSec 90
        }
        if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -ne $packages[$name]) {
            throw "Unexpected SHA256 for $name $version. Check or remove $archive and rebuild."
        }
        if ($source -ne $archive) { Move-Item -LiteralPath $source -Destination $archive }
    } finally {
        if ($source -ne $archive -and (Test-Path -LiteralPath $source)) {
            Remove-Item -LiteralPath $source -Force
        }
    }

    # Read the DLL from the verified package. A running app may lock an identical DLL.
    $zip = [System.IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $entry = $zip.GetEntry("lib/netstandard2.0/$name.dll")
        $dest = Join-Path $bin "$name.dll"
        if (Test-Path -LiteralPath $dest) {
            $stream = $entry.Open()
            try { $hash = (Get-FileHash -InputStream $stream -Algorithm SHA256).Hash }
            finally { $stream.Dispose() }
            if ((Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash -eq $hash) { continue }
        }
        [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $dest, $true)
    } finally {
        $zip.Dispose()
    }
}
