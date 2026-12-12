@echo off
chcp 65001 >nul
echo ============================================
echo  Установка нейросети Demucs (чистый минус)
echo  Нужен запуск ОТ ИМЕНИ АДМИНИСТРАТОРА.
echo  Займёт 5-15 минут и ~2 ГБ на диске.
echo ============================================
echo.
echo [1/4] Ставлю отдельный Python 3.12 (бот остаётся на своём Python)...
choco install python312 -y
echo.
echo [2/4] Ставлю PyTorch...
C:\Python312\python.exe -m pip install pyTelegramBotAPI
C:\Python312\python.exe -m pip install --upgrade pip
C:\Python312\python.exe -m pip install torch==2.5.1 torchaudio==2.5.1
echo.
echo [3/4] Ставлю Demucs...
C:\Python312\python.exe -m pip install demucs
echo.
echo [4/4] Скачиваю модель нейросети (~80 МБ)...
C:\Python312\python.exe -c "from demucs.pretrained import get_model; get_model('htdemucs'); print('Model ready')"
echo.
echo Готово! Перезапусти бота: в его окне Ctrl+C, потом python bot.py
echo В окне бота должно появиться: Нейросеть-минус (Demucs): ВКЛ
pause
