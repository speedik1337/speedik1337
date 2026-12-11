@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Установка библиотеки...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
echo.
echo Готово. Заполни config.ini и запусти start_bot.bat
pause
