# Останавливает автоответчик.
$shell = New-Object -ComObject WScript.Shell
$bot = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*userbot.py*' }

if (-not $bot) {
    $shell.Popup("Автоответчик и так выключен.", 3, "Автоответчик", 64) | Out-Null
    exit
}
$bot | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$shell.Popup("Автоответчик выключен.", 3, "Автоответчик", 64) | Out-Null