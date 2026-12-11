# -*- coding: utf-8 -*-
"""
Бот-воронка: приветствие с фото и кнопками + приём заявок.

Что делает:
  /start  -> показывает фото + приветственный текст + кнопки (ссылка в личку/канал).
  Тебе (админу) приходит уведомление: кто нажал старт (имя, @логин, id).
  /stats  -> сколько всего пользователей (только для админа).

Настройки: config.ini рядом с этим файлом.
Зависимость: pip install pyTelegramBotAPI
Запуск: двойной клик по start_bot.bat (или python bot.py)
"""

import os
import sys
import json
import time
import configparser
from datetime import datetime

try:
    import telebot
    from telebot import types
except ImportError:
    print("Не установлена библиотека pyTelegramBotAPI.")
    print("Установи:  pip install pyTelegramBotAPI")
    input("Нажми Enter, чтобы закрыть...")
    sys.exit(1)

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.ini")
USERS_PATH = os.path.join(HERE, "users.json")


def die(msg):
    print("\n[ОШИБКА] " + msg)
    input("\nНажми Enter, чтобы закрыть...")
    sys.exit(1)


def load_config():
    if not os.path.exists(CONFIG_PATH):
        die("Не найден config.ini рядом с bot.py")
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_PATH, encoding="utf-8")

    try:
        token = cfg.get("telegram", "token").strip()
        admins_raw = cfg.get("telegram", "admin_ids").strip()
    except Exception as e:
        die("В config.ini не хватает настроек [telegram]: " + str(e))

    if not token or "ВСТАВЬ" in token:
        die("Не указан токен бота в config.ini")
    if not admins_raw or "ВСТАВЬ" in admins_raw:
        die("Не указан admin_ids (твой Telegram ID) в config.ini")

    admins = set()
    for p in admins_raw.replace(";", ",").split(","):
        p = p.strip()
        if p.isdigit():
            admins.add(int(p))
    if not admins:
        die("admin_ids должен быть числом (Telegram ID).")

    photo = cfg.get("welcome", "photo", fallback="").strip()

    # текст: убираем ведущие отступы, строку "." превращаем в пустую (разделитель абзацев)
    raw = cfg.get("welcome", "text", fallback="Здравствуйте!")
    lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        lines.append("" if s == "." else s)
    text = "\n".join(lines).strip() or "Здравствуйте!"

    buttons = []
    if cfg.has_section("buttons"):
        for key in cfg.options("buttons"):
            val = cfg.get("buttons", key).strip()
            if not val or "|" not in val:
                continue
            label, url = val.split("|", 1)
            label, url = label.strip(), url.strip()
            if label and url and "ТВОЙ" not in url.upper():
                buttons.append((label, url))

    notify = cfg.getboolean("leads", "notify_on_start", fallback=True)
    count = cfg.getboolean("leads", "count_users", fallback=True)

    return {
        "token": token, "admins": admins, "photo": photo, "text": text,
        "buttons": buttons, "notify": notify, "count": count,
    }


CFG = load_config()
bot = telebot.TeleBot(CFG["token"], parse_mode="HTML")


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}")


# ------- учёт пользователей (простой json) -------
def load_users():
    try:
        with open(USERS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_user(u):
    if not CFG["count"]:
        return False
    users = load_users()
    uid = str(u.id)
    is_new = uid not in users
    users[uid] = {
        "name": u.first_name or "",
        "username": u.username or "",
        "last": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        with open(USERS_PATH, "w", encoding="utf-8") as f:
            json.dump(users, f, ensure_ascii=False, indent=1)
    except Exception as e:
        log(f"Не смог сохранить users.json: {e}")
    return is_new


def kb():
    if not CFG["buttons"]:
        return None
    markup = types.InlineKeyboardMarkup()
    for label, url in CFG["buttons"]:
        markup.add(types.InlineKeyboardButton(label, url=url))
    return markup


def esc(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@bot.message_handler(commands=["start"])
def on_start(message):
    u = message.from_user
    is_new = save_user(u)
    text = CFG["text"].replace("{name}", esc(u.first_name or "друг"))

    sent = False
    photo = CFG["photo"]
    try:
        if photo:
            if photo.lower().startswith("http"):
                bot.send_photo(message.chat.id, photo, caption=text, reply_markup=kb())
                sent = True
            else:
                path = photo if os.path.isabs(photo) else os.path.join(HERE, photo)
                if os.path.isfile(path):
                    with open(path, "rb") as f:
                        bot.send_photo(message.chat.id, f, caption=text, reply_markup=kb())
                    sent = True
                else:
                    log(f"Фото не найдено: {path} — отправляю без фото.")
    except Exception as e:
        log(f"Не смог отправить фото: {e} — отправляю текстом.")

    if not sent:
        bot.send_message(message.chat.id, text, reply_markup=kb())

    log(f"/start от {u.first_name} (@{u.username}, id={u.id}){' [новый]' if is_new else ''}")

    # уведомление админу
    if CFG["notify"]:
        uname = f"@{u.username}" if u.username else "без @username"
        note = (f"🔔 <b>Новый клиент</b>\n"
                f"Имя: {esc(u.first_name or '')} {esc(u.last_name or '')}\n"
                f"Логин: {esc(uname)}\n"
                f"ID: <code>{u.id}</code>\n"
                f"{'🆕 впервые' if is_new else '↩️ уже писал раньше'}")
        for admin in CFG["admins"]:
            try:
                bot.send_message(admin, note)
            except Exception:
                pass


@bot.message_handler(commands=["id"])
def on_id(message):
    bot.reply_to(message, f"Твой Telegram ID: <code>{message.from_user.id}</code>")


@bot.message_handler(commands=["stats"])
def on_stats(message):
    if message.from_user.id not in CFG["admins"]:
        return
    users = load_users()
    bot.reply_to(message, f"👥 Всего пользователей: <b>{len(users)}</b>")


@bot.message_handler(func=lambda m: True, content_types=["text"])
def on_any(message):
    # любой текст -> снова показываем приветствие с кнопками
    on_start(message)


def main():
    me = bot.get_me()
    print("=" * 52)
    print(f"  Бот @{me.username} запущен.")
    print(f"  Админ(ы): {', '.join(map(str, CFG['admins']))}")
    print(f"  Кнопок: {len(CFG['buttons'])}  |  Фото: {'да' if CFG['photo'] else 'нет'}")
    print("  Закрой окно, чтобы остановить бота.")
    print("=" * 52)
    log("Жду /start …")
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=30)
        except Exception as e:
            log(f"Сбой соединения: {e}. Переподключаюсь через 5 сек…")
            time.sleep(5)


if __name__ == "__main__":
    main()
