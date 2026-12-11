# ============================================================
#  Автоустановка для Song-бота на Windows Server (VPS).
#  Ставит: Chocolatey -> Python -> ffmpeg -> библиотеку бота.
#
#  Как запустить:
#   1) Нажми Пуск -> набери "PowerShell" -> ПКМ -> "Запуск от имени администратора".
#   2) Выполни:
#        Set-ExecutionPolicy Bypass -Scope Process -Force
#        cd "путь\к\папке\song_bot"
#        .\setup_vps.ps1
# ============================================================

Write-Host "=== Установка окружения для Song-бота ===" -ForegroundColor Cyan

# 1. Chocolatey (менеджер пакетов для Windows)
if (-not (Get-Command choco -ErrorAction SilentlyContinue)) {
    Write-Host "Ставлю Chocolatey..." -ForegroundColor Yellow
    Set-ExecutionPolicy Bypass -Scope Process -Force
    [System.Net.ServicePointManager]::SecurityProtocol = 3072
    Invoke-Expression ((New-Object System.Net.WebClient).DownloadString('https://community.chocolatey.org/install.ps1'))
} else {
    Write-Host "Chocolatey уже есть." -ForegroundColor Green
}

# 2. Python + ffmpeg
Write-Host "Ставлю Python и ffmpeg..." -ForegroundColor Yellow
choco install -y python ffmpeg

# 3. Обновляем PATH в текущей сессии, чтобы python/ffmpeg стали видны сразу
$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + `
            [System.Environment]::GetEnvironmentVariable("Path","User")

# 4. Проверка
Write-Host "`nПроверка:" -ForegroundColor Cyan
python --version
ffmpeg -version | Select-Object -First 1

# 5. Библиотека бота (обязательно)
Write-Host "`nСтавлю библиотеку бота..." -ForegroundColor Yellow
python -m pip install --upgrade pip
python -m pip install pyTelegramBotAPI

Write-Host "`n=== Базовая установка завершена ===" -ForegroundColor Green
Write-Host "Дальше:" -ForegroundColor Cyan
Write-Host "  - Впиши токен в config.ini"
Write-Host "  - (необязательно) подбор темпа + ИИ:  python -m pip install librosa anthropic"
Write-Host "  - Запусти бота:  python bot.py   (или двойной клик по start_bot.bat)"
Write-Host "`nЕсли 'python' или 'ffmpeg' не находятся — ЗАКРОЙ и снова ОТКРОЙ PowerShell." -ForegroundColor Yellow
