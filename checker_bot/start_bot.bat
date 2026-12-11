@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Запуск Telegram-бота чекера...
echo.
python bot.py
echo.
echo Бот остановлен.
pause
