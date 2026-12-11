@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Установка доп. возможностей: подбор темпа (librosa) и ИИ-советчик (anthropic).
echo Это может занять несколько минут...
python -m pip install librosa anthropic
echo.
echo Готово.
pause
