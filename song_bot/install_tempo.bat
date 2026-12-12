@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Установка подбора темпа при склейке (librosa)...
python -m pip install librosa
echo.
echo Готово.
pause
