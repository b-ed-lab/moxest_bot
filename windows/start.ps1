# Запускает автоответчик в фоне, без окна. -Quiet — без всплывающего сообщения (для автозапуска).
param([switch]$Quiet)

$root = Split-Path $PSScriptRoot -Parent
$shell = New-Object -ComObject WScript.Shell

function Find-Bot {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -like '*userbot.py*' }
}

if (Find-Bot) {
    if (-not $Quiet) { $shell.Popup("Автоответчик уже работает.", 3, "Автоответчик", 64) | Out-Null }
    exit
}

New-Item -ItemType Directory -Force "$root\data" | Out-Null
$log = "$root\data\userbot.log"
$env:PYTHONIOENCODING = "utf-8"
Start-Process -FilePath "$root\.venv\Scripts\python.exe" -ArgumentList "userbot.py" `
    -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput "$root\data\userbot.out.log" -RedirectStandardError $log

if ($Quiet) { exit }

for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Seconds 1
    $text = Get-Content $log -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
    if ($text -match "Вошёл как") {
        $shell.Popup("Автоответчик включён.", 3, "Автоответчик", 64) | Out-Null
        exit
    }
    if (-not (Find-Bot)) { break }
}
$tail = (Get-Content $log -Encoding UTF8 -Tail 5 -ErrorAction SilentlyContinue) -join "`n"
$shell.Popup("Не получилось запустить автоответчик.`n`n$tail", 0, "Автоответчик", 16) | Out-Null