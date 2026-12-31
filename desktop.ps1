$ErrorActionPreference = "Stop"
$desk = [Environment]::GetFolderPath('DesktopDirectory')
$destination = Join-Path $desk '会议录音笔.lnk'
$target = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'bin\MeetingAI.exe')).Path
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($destination)
if ((Test-Path -LiteralPath $destination) -and ($link.TargetPath -ne $target)) {
    throw "桌面已有其他同名快捷方式，未覆盖。"
}
$link.TargetPath = $target
$link.WorkingDirectory = $PSScriptRoot
$link.IconLocation = "$target,0"
$link.Description = '会议录音笔 · Zoom、Teams、腾讯会议、飞书会议和现场讨论，自动整理会议纪要'
$link.WindowStyle = 1
$link.Save()
$saved = $shell.CreateShortcut($destination)
if (($saved.TargetPath -ne $target) -or !(Test-Path -LiteralPath $saved.TargetPath)) {throw "检查快捷方式失败"}
[PSCustomObject]@{ Shortcut = $destination; Target = $saved.TargetPath; WorkingDirectory = $saved.WorkingDirectory }
