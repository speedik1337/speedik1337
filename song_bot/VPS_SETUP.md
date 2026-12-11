# Запуск Song-бота на Windows-VPS (Amazon EC2)

Железо 2 vCPU / 8 ГБ / 30 ГБ — подходит. Следи только за местом на диске
(Windows ~20 ГБ; demucs, если поставишь, ещё ~3–5 ГБ).

## 1. Зайти на сервер
Подключись по **RDP** (Подключение к удалённому рабочему столу) по IP, логин/пароль из Amazon.

## 2. Поставить всё одним скриптом
1. Пуск → набери **PowerShell** → ПКМ → **Запуск от имени администратора**.
2. Выполни по очереди:
   ```powershell
   Set-ExecutionPolicy Bypass -Scope Process -Force
   cd "C:\song_bot"        # папка, куда положил файлы бота
   .\setup_vps.ps1
   ```
   Скрипт сам поставит Chocolatey, Python, ffmpeg и библиотеку бота.
3. **Закрой и снова открой** PowerShell (чтобы обновился PATH).

Если хочешь руками, без скрипта:
- Python — python.org, галочка «Add Python to PATH».
- ffmpeg — gyan.dev, распаковать, добавить `bin` в PATH.
- `python -m pip install pyTelegramBotAPI`

## 3. Залить файлы бота на сервер
Любой способ:
- Проще всего — на GitHub нажми **Code → Download ZIP**, скачай прямо в браузере
  на сервере, распакуй в `C:\song_bot`.
- Или установи git (`choco install -y git`) и `git clone <ссылка>`.

## 4. Настроить и запустить
1. Открой `config.ini`, впиши токен от @BotFather (и ключ Claude в `[ai]`, если нужен ИИ).
2. (необязательно) `python -m pip install librosa anthropic` — подбор темпа и ИИ.
3. Запуск: двойной клик по `start_bot.bat` или `python bot.py`.

## 5. Чтобы бот работал 24/7 (важно!)
- Если просто запустить `start_bot.bat` и **свернуть/отключить RDP** (крестиком) —
  бот продолжит работать.
- Но если ты **выйдешь из системы (Log off)** — бот остановится.

Чтобы бот жил всегда и сам поднимался после перезагрузки — сделай его службой
через **NSSM**:
```powershell
choco install -y nssm
nssm install SongBot "C:\Python3xx\python.exe" "C:\song_bot\bot.py"
nssm set SongBot AppDirectory "C:\song_bot"
nssm start SongBot
```
(путь к python.exe узнаешь командой `where python`).
Управление: `nssm stop SongBot`, `nssm restart SongBot`, `nssm remove SongBot confirm`.

## 6. Безопасность
- Поставь **сложный пароль** администратора.
- В Amazon в Security Group открой **RDP (порт 3389) только для своего IP**, не для всех.
- Больше никакие порты для бота открывать не нужно — он сам ходит к Telegram.

## Диск заканчивается?
Папка `work` в боте накапливает временные файлы. Можно изредка чистить её
содержимое, когда бот остановлен. Бот удаляет промежуточные файлы, но итоговые/
обложки могут оставаться.
