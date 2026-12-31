$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$version = '1.0.3405.78'
$cache = Join-Path $root "packages\WebView2-$version"
$archive = Join-Path $cache 'sdk.zip'
$sdk = Join-Path $cache 'sdk'
$bin = Join-Path $root 'bin'
if (!(Test-Path -LiteralPath $archive)) {
    New-Item -ItemType Directory -Path $cache -Force | Out-Null
    $url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $archive -TimeoutSec 90
}
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne 'D035807B2AABA871E8C014759626F566E96934E6CE6F0587056EE81D5228C373') {
    throw 'Unexpected WebView2 SDK hash'
}
if (!(Test-Path -LiteralPath "$sdk\lib\net462\Microsoft.Web.WebView2.WinForms.dll")) {
    Expand-Archive -LiteralPath $archive -DestinationPath $sdk -Force
}
foreach ($file in @('lib\net462\Microsoft.Web.WebView2.Core.dll','lib\net462\Microsoft.Web.WebView2.WinForms.dll','runtimes\win-x64\native\WebView2Loader.dll')) {
    $src = Join-Path $sdk $file
    $sig = Get-AuthenticodeSignature -LiteralPath $src
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notlike 'CN=Microsoft Corporation,*') {
        throw "Invalid Microsoft signature on $file"
    }
    $dest = Join-Path $bin (Split-Path -Leaf $src)
    if (!(Test-Path -LiteralPath $dest) -or (Get-FileHash -LiteralPath $src).Hash -ne (Get-FileHash -LiteralPath $dest).Hash) {
        Copy-Item -LiteralPath $src -Destination $dest -Force
    }
}
foreach ($name in @('LICENSE.txt','NOTICE.txt')) {
    Copy-Item -LiteralPath "$sdk\$name" -Destination "$bin\WebView2-$name" -Force
}
