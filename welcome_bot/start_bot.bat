@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Запуск бота-воронки...
echo.
python bot.py
echo.
echo Бот остановлен.
pause
