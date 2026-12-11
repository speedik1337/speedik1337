# -*- coding: utf-8 -*-
"""
Telegram-бот для запуска локального чекера (Windows).

Что делает:
  1. Принимает файл(ы), присланные в бот.
  2. Кладёт их во входную папку чекера.
  3. Запускает exe чекера и ждёт завершения.
  4. Забирает новые/изменённые файлы из выходных папок и консольный вывод.
  5. Присылает результаты обратно в Telegram.

Запуск:  двойной клик по start_bot.bat  (или:  python bot.py)
Настройки:  config.ini рядом с этим файлом.

Зависимость:  pip install pyTelegramBotAPI
"""

import os
import sys
import time
import glob
import shutil
import subprocess
import configparser
from datetime import datetime

try:
    import telebot
    from telebot import apihelper
except ImportError:
    print("Не установлена библиотека pyTelegramBotAPI.")
    print("Установи её командой:  pip install pyTelegramBotAPI")
    input("Нажми Enter, чтобы закрыть...")
    sys.exit(1)

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.ini")


# ----------------------------------------------------------------- конфиг
def die(msg):
    print("\n[ОШИБКА] " + msg)
    input("\nНажми Enter, чтобы закрыть...")
    sys.exit(1)


def load_config():
    if not os.path.exists(CONFIG_PATH):
        die("Не найден файл config.ini рядом с bot.py")
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_PATH, encoding="utf-8")

    try:
        token = cfg.get("telegram", "token").strip()
        allowed_raw = cfg.get("telegram", "allowed_users").strip()
        exe = cfg.get("checker", "exe").strip()
        input_dir = cfg.get("checker", "input_dir").strip()
        output_raw = cfg.get("checker", "output_dirs").strip()
    except Exception as e:
        die("В config.ini не хватает настроек: " + str(e))

    clear_input = cfg.getboolean("checker", "clear_input_before", fallback=False)
    timeout = cfg.getint("checker", "timeout_seconds", fallback=0)
    ext_raw = cfg.get("checker", "allowed_extensions", fallback="*").strip()

    # проверки «на дурака»
    if not token or "ВСТАВЬ" in token:
        die("В config.ini не указан токен бота (секция [telegram], token).")
    if not allowed_raw or "ВСТАВЬ" in allowed_raw:
        die("В config.ini не указан твой Telegram ID (секция [telegram], allowed_users).")

    allowed = set()
    for part in allowed_raw.replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit():
            allowed.add(int(part))
    if not allowed:
        die("allowed_users должен содержать числовой Telegram ID.")

    out_dirs = [p.strip() for p in output_raw.split(",") if p.strip()]
    exts = set()
    for e in ext_raw.split(","):
        e = e.strip().lower().lstrip(".")
        if e:
            exts.add(e)

    if not os.path.isfile(exe):
        print("[ВНИМАНИЕ] exe чекера не найден по пути:\n   " + exe)
        print("           Проверь путь в config.ini. Бот запустится, но запуск упадёт.")

    return {
        "token": token,
        "allowed": allowed,
        "exe": exe,
        "input_dir": input_dir,
        "output_dirs": out_dirs,
        "clear_input": clear_input,
        "timeout": timeout if timeout > 0 else None,
        "exts": exts,
    }


CFG = load_config()
bot = telebot.TeleBot(CFG["token"], parse_mode=None)


# ----------------------------------------------------------------- утилиты
def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}")


def is_allowed(message):
    return message.from_user and message.from_user.id in CFG["allowed"]


def ext_ok(filename):
    if "*" in CFG["exts"] or not CFG["exts"]:
        return True
    ext = os.path.splitext(filename)[1].lower().lstrip(".")
    return ext in CFG["exts"]


def snapshot(dirs):
    """Запоминаем файлы и их время изменения во всех выходных папках."""
    state = {}
    for d in dirs:
        for path in glob.glob(os.path.join(d, "**", "*"), recursive=True):
            if os.path.isfile(path):
                try:
                    state[path] = os.path.getmtime(path)
                except OSError:
                    pass
    return state


def find_results(dirs, before):
    """Файлы, которые появились или изменились после запуска чекера."""
    results = []
    for d in dirs:
        for path in glob.glob(os.path.join(d, "**", "*"), recursive=True):
            if not os.path.isfile(path):
                continue
            try:
                m = os.path.getmtime(path)
            except OSError:
                continue
            if path not in before or m > before[path] + 0.0001:
                results.append(path)
    # самые свежие — первыми
    results.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return results


def run_checker():
    """Запускает exe чекера, возвращает (код возврата, текст вывода)."""
    exe = CFG["exe"]
    workdir = os.path.dirname(exe) or HERE
    try:
        proc = subprocess.run(
            [exe],
            cwd=workdir,
            stdin=subprocess.DEVNULL,         # чтобы «нажмите любую клавишу» не висело вечно
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=CFG["timeout"],
        )
        out = proc.stdout.decode("cp866", errors="replace") if proc.stdout else ""
        return proc.returncode, out
    except subprocess.TimeoutExpired as e:
        out = (e.stdout.decode("cp866", errors="replace") if e.stdout else "")
        return None, out + f"\n\n[Прервано по таймауту {CFG['timeout']} сек]"
    except FileNotFoundError:
        return -1, f"[Не найден exe: {exe}]"
    except Exception as e:
        return -1, f"[Ошибка запуска: {e}]"


# ----------------------------------------------------------------- хендлеры
@bot.message_handler(commands=["start", "help"])
def cmd_start(message):
    if not is_allowed(message):
        bot.reply_to(message, "Доступ запрещён.")
        log(f"Отказ в доступе: id={message.from_user.id if message.from_user else '?'}")
        return
    bot.reply_to(
        message,
        "Привет! Пришли мне файл — я положу его в чекер, запущу и верну результаты.\n\n"
        "Команды:\n"
        "/run — запустить чекер без нового файла (по тому, что уже в папке)\n"
        "/id — показать твой Telegram ID",
    )


@bot.message_handler(commands=["id"])
def cmd_id(message):
    uid = message.from_user.id if message.from_user else "?"
    bot.reply_to(message, f"Твой Telegram ID: {uid}")


@bot.message_handler(commands=["run"])
def cmd_run(message):
    if not is_allowed(message):
        bot.reply_to(message, "Доступ запрещён.")
        return
    process_and_reply(message, incoming_name=None)


@bot.message_handler(content_types=["document"])
def on_document(message):
    if not is_allowed(message):
        bot.reply_to(message, "Доступ запрещён.")
        log(f"Отказ в доступе (файл): id={message.from_user.id if message.from_user else '?'}")
        return

    doc = message.document
    fname = doc.file_name or f"file_{doc.file_unique_id}"

    if not ext_ok(fname):
        bot.reply_to(message, f"Файлы «{os.path.splitext(fname)[1]}» не разрешены. "
                              f"Разрешено: {', '.join(sorted(CFG['exts']))}")
        return

    try:
        os.makedirs(CFG["input_dir"], exist_ok=True)
    except Exception as e:
        bot.reply_to(message, f"Не удалось создать входную папку: {e}")
        return

    if CFG["clear_input"]:
        for p in glob.glob(os.path.join(CFG["input_dir"], "*")):
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    # качаем файл во входную папку
    try:
        info = bot.get_file(doc.file_id)
        data = bot.download_file(info.file_path)
        dest = os.path.join(CFG["input_dir"], os.path.basename(fname))
        with open(dest, "wb") as f:
            f.write(data)
        log(f"Принят файл: {fname} ({len(data)} байт) -> {dest}")
    except Exception as e:
        bot.reply_to(message, f"Не смог сохранить файл: {e}")
        return

    bot.reply_to(message, f"Файл «{fname}» принят. Запускаю чекер…")
    process_and_reply(message, incoming_name=fname)


# ----------------------------------------------------------------- основной цикл
def process_and_reply(message, incoming_name):
    chat_id = message.chat.id
    before = snapshot(CFG["output_dirs"])

    t0 = time.time()
    code, out = run_checker()
    dt = time.time() - t0
    log(f"Чекер отработал за {dt:.1f} сек, код={code}")

    results = find_results(CFG["output_dirs"], before)

    # сводка + консольный вывод
    head = f"Готово за {dt:.0f} сек. Код возврата: {code}.\n"
    head += f"Файлов-результатов: {len(results)}."
    bot.send_message(chat_id, head)

    if out and out.strip():
        text = out.strip()
        # Telegram ограничивает сообщение ~4096 символами
        if len(text) <= 3900:
            bot.send_message(chat_id, "Консоль:\n" + text)
        else:
            tmp = os.path.join(HERE, "console_output.txt")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(out)
            with open(tmp, "rb") as f:
                bot.send_document(chat_id, f, visible_file_name="console_output.txt",
                                  caption="Консольный вывод (полный)")

    if not results:
        bot.send_message(chat_id, "Новых файлов в выходных папках не появилось. "
                                  "Проверь пути output_dirs в config.ini.")
        return

    # отправляем результаты (не больше 25 файлов за раз, чтобы не спамить)
    MAX_FILES = 25
    for path in results[:MAX_FILES]:
        try:
            size = os.path.getsize(path)
            if size > 49 * 1024 * 1024:   # лимит Telegram ~50 МБ
                bot.send_message(chat_id, f"Файл «{os.path.basename(path)}» слишком большой "
                                          f"({size/1024/1024:.0f} МБ) — не отправляю.")
                continue
            with open(path, "rb") as f:
                bot.send_document(chat_id, f, visible_file_name=os.path.basename(path))
            log(f"Отправлен результат: {path}")
        except Exception as e:
            bot.send_message(chat_id, f"Не смог отправить «{os.path.basename(path)}»: {e}")

    if len(results) > MAX_FILES:
        bot.send_message(chat_id, f"…и ещё {len(results) - MAX_FILES} файл(ов). "
                                  f"Забери их вручную из выходной папки.")


@bot.message_handler(func=lambda m: True, content_types=["text"])
def on_text(message):
    if not is_allowed(message):
        bot.reply_to(message, "Доступ запрещён.")
        return
    bot.reply_to(message, "Пришли файл документом (скрепка → Файл), "
                          "или команду /run, чтобы прогнать то, что уже в папке.")


# ----------------------------------------------------------------- старт
def main():
    print("=" * 56)
    print("  Telegram-бот чекера запущен.")
    print(f"  Чекер:        {CFG['exe']}")
    print(f"  Входная папка:{CFG['input_dir']}")
    print(f"  Выход:        {', '.join(CFG['output_dirs'])}")
    print(f"  Доступ:       {', '.join(map(str, CFG['allowed']))}")
    print("  Закрой это окно, чтобы остановить бота.")
    print("=" * 56)
    log("Жду сообщения…")
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=30)
        except Exception as e:
            log(f"Сбой соединения: {e}. Переподключаюсь через 5 сек…")
            time.sleep(5)


if __name__ == "__main__":
    main()
