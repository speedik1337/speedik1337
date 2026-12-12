@echo off
chcp 65001 >nul
echo === Установка распознавания текста по голосу (Whisper) ===
echo Нужен Python 3.12 (тот же, что для Demucs). Ставлю, если его нет...
choco install python312 -y
C:\Python312\python.exe -m pip install pyTelegramBotAPI
C:\Python312\python.exe -m pip install --upgrade pip
C:\Python312\python.exe -m pip install faster-whisper
echo Скачиваю модель (около 500 МБ, один раз)...
C:\Python312\python.exe -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8'); print('Model ready')"
echo.
echo Готово. Перезапусти бота (start_bot.bat).
pause
