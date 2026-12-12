@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if exist C:\Python312\python.exe C:\Python312\python.exe -m pip install -r requirements.txt
echo.
echo Готово. Проверь, что установлен ffmpeg, впиши токен в config.ini и запусти start_bot.bat
pause
