@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Установка умного бит-мэтчинга (librosa). Это может занять несколько минут...
python -m pip install librosa
echo.
echo Готово. Теперь склейка будет сама подбирать темп.
pause
