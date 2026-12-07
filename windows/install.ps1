# Создаёт ярлыки «включить/выключить» на рабочем столе и автозапуск при входе в Windows.
# -NoAutostart — только ярлыки. -Remove — убрать всё.
param([switch]$NoAutostart, [switch]$Remove)

$shell = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath("Desktop")
$startup = [Environment]::GetFolderPath("Startup")
$links = @{
    "$desktop\Автоответчик - включить.lnk"  = @("start.ps1", "", 137)
    "$desktop\Автоответчик - выключить.lnk" = @("stop.ps1", "", 131)
    "$startup\Автоответчик.lnk"              = @("start.ps1", "-Quiet", 137)
}

foreach ($path in $links.Keys) {
    Remove-Item $path -ErrorAction SilentlyContinue
    if ($Remove) { continue }
    if ($NoAutostart -and $path.StartsWith($startup)) { continue }
    $script, $extra, $icon = $links[$path]
    # WScript.Shell не умеет сохранять ярлык с кириллицей в имени, поэтому сохраняем и переименовываем.
    $tmp = Join-Path (Split-Path $path) "busybot-$([guid]::NewGuid().ToString('N')).lnk"
    $link = $shell.CreateShortcut($tmp)
    $link.TargetPath = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
    $link.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSScriptRoot\$script`" $extra".Trim()
    $link.WorkingDirectory = Split-Path $PSScriptRoot -Parent
    $link.IconLocation = "$env:WINDIR\System32\shell32.dll,$icon"
    $link.WindowStyle = 7
    $link.Save()
    Move-Item $tmp $path -Force
    Write-Output "Создан: $path"
}
if ($Remove) { Write-Output "Ярлыки и автозапуск удалены." }