# -*- coding: utf-8 -*-
"""
Telegram-бот для редактирования песен.

Присылаешь аудио -> кнопки:
  🐌 Slowed      — замедлить + reverb
  ⚡ Speed up    — ускорить (nightcore)
  🎧 8D          — объёмный «кружащийся» звук
  🔊 Бас         — усилить низы
  ✂️ Обрезать    — вырезать кусок (например 0:15 1:20)
  🖼 Обложка     — следующее фото станет обложкой
  📝 Название    — изменить название трека
  🎤 Исполнитель — изменить исполнителя
  ♻️ Сброс       — вернуть оригинал
  ✅ Прислать    — получить итоговый файл

Эффекты накладываются друг на друга. После каждого бот присылает результат.

Требования:
  - Python + pip install pyTelegramBotAPI
  - ffmpeg и ffprobe в PATH  (https://www.gyan.dev/ffmpeg/builds/ — ffmpeg-release-essentials)
Запуск: start_bot.bat  (или python bot.py)
"""

import os
import sys
import time
import shutil
import tempfile
import subprocess
import configparser
from datetime import datetime

try:
    import telebot
    from telebot import types
except ImportError:
    print("Нет библиотеки pyTelegramBotAPI.  Установи:  pip install pyTelegramBotAPI")
    input("Enter для выхода...")
    sys.exit(1)

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
os.makedirs(WORK, exist_ok=True)
CONFIG_PATH = os.path.join(HERE, "config.ini")


def die(msg):
    print("\n[ОШИБКА] " + msg)
    input("\nEnter для выхода...")
    sys.exit(1)


def which(name):
    return shutil.which(name) or shutil.which(name + ".exe")


FFMPEG = which("ffmpeg")
FFPROBE = which("ffprobe")

# ------------- конфиг -------------
cfg = configparser.ConfigParser()
if os.path.exists(CONFIG_PATH):
    cfg.read(CONFIG_PATH, encoding="utf-8")
TOKEN = cfg.get("telegram", "token", fallback="").strip()
if not TOKEN or "ВСТАВЬ" in TOKEN:
    die("Укажи токен бота в config.ini  (секция [telegram], token)")
# опциональные пути к ffmpeg из конфига
if not FFMPEG:
    FFMPEG = cfg.get("tools", "ffmpeg", fallback="").strip() or None
if not FFPROBE:
    FFPROBE = cfg.get("tools", "ffprobe", fallback="").strip() or None
if not FFMPEG or not FFPROBE:
    die("Не найден ffmpeg/ffprobe. Установи ffmpeg и добавь в PATH, "
        "или пропиши полные пути в config.ini (секция [tools]).")

bot = telebot.TeleBot(TOKEN, parse_mode=None)
sessions = {}   # user_id -> dict


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}")


# ------------- ffmpeg helpers -------------
def run(args):
    p = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *args],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[-500:])


def probe_sr(path):
    try:
        p = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0",
                            "-show_entries", "stream=sample_rate",
                            "-of", "default=nk=1:nw=1", path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        sr = int(p.stdout.decode().strip() or "44100")
        return sr if 8000 <= sr <= 192000 else 44100
    except Exception:
        return 44100


def probe_dur(path):
    try:
        p = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nk=1:nw=1", path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return float(p.stdout.decode().strip() or "0")
    except Exception:
        return 0.0


def read_tag(path, key):
    try:
        p = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                            f"format_tags={key}", "-of", "default=nk=1:nw=1", path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return p.stdout.decode("utf-8", "replace").strip()
    except Exception:
        return ""


def new_base(uid):
    return os.path.join(WORK, f"{uid}_{int(time.time()*1000)}.mp3")


def apply_filter(uid, af):
    s = sessions[uid]
    out = new_base(uid)
    run(["-i", s["base"], "-map", "0:a", "-af", af,
         "-c:a", "libmp3lame", "-b:a", "256k", out])
    _swap_base(s, out)


def _swap_base(s, out):
    old = s.get("base")
    s["base"] = out
    if old and old != out and os.path.exists(old) and old != s.get("orig"):
        try:
            os.remove(old)
        except OSError:
            pass


# ------------- рендер и отправка -------------
def render(uid):
    s = sessions[uid]
    out = os.path.join(WORK, f"{uid}_final.mp3")
    args = ["-i", s["base"]]
    maps = ["-map", "0:a"]
    if s.get("cover"):
        args += ["-i", s["cover"]]
        maps = ["-map", "0:a", "-map", "1:0", "-c:v", "mjpeg",
                "-metadata:s:v", "title=Album cover", "-disposition:v", "attached_pic"]
    args += maps + ["-c:a", "libmp3lame", "-b:a", "256k", "-id3v2_version", "3"]
    if s.get("title"):
        args += ["-metadata", f"title={s['title']}"]
    if s.get("artist"):
        args += ["-metadata", f"artist={s['artist']}"]
    args += [out]
    run(args)
    return out


def thumb_for(uid):
    s = sessions[uid]
    if not s.get("cover"):
        return None
    t = os.path.join(WORK, f"{uid}_thumb.jpg")
    try:
        run(["-i", s["cover"], "-vf", "scale=320:320:force_original_aspect_ratio=increase,crop=320:320",
             "-q:v", "4", t])
        return t if os.path.getsize(t) < 190000 else None
    except Exception:
        return None


def send_result(chat_id, uid, note=""):
    try:
        out = render(uid)
    except Exception as e:
        bot.send_message(chat_id, f"Не удалось обработать: {e}")
        return
    s = sessions[uid]
    th = thumb_for(uid)
    cap = note or "Готово"
    try:
        with open(out, "rb") as f:
            kw = dict(caption=cap, title=s.get("title") or None,
                      performer=s.get("artist") or None, reply_markup=menu())
            if th:
                with open(th, "rb") as tf:
                    bot.send_audio(chat_id, f, thumbnail=tf, **kw)
            else:
                bot.send_audio(chat_id, f, **kw)
    except TypeError:
        # старые версии API: параметр называется thumb
        with open(out, "rb") as f:
            bot.send_audio(chat_id, f, caption=cap, title=s.get("title") or None,
                           performer=s.get("artist") or None, reply_markup=menu())


# ------------- меню -------------
def menu():
    m = types.InlineKeyboardMarkup(row_width=2)
    B = types.InlineKeyboardButton
    m.add(B("🐌 Slowed", callback_data="slowed"), B("⚡ Speed up", callback_data="speed"))
    m.add(B("🎧 8D", callback_data="d8"), B("🔊 Бас", callback_data="bass"))
    m.add(B("✂️ Обрезать", callback_data="trim"), B("🖼 Обложка", callback_data="cover"))
    m.add(B("📝 Название", callback_data="title"), B("🎤 Исполнитель", callback_data="artist"))
    m.add(B("♻️ Сброс", callback_data="reset"), B("✅ Прислать", callback_data="send"))
    return m


# ------------- приём аудио -------------
def accept_audio(message, file_id, fname, title="", artist=""):
    uid = message.from_user.id
    try:
        info = bot.get_file(file_id)
    except Exception as e:
        bot.reply_to(message, f"Файл слишком большой или недоступен (лимит ботов ~20 МБ). {e}")
        return
    data = bot.download_file(info.file_path)
    orig = os.path.join(WORK, f"{uid}_orig.mp3")
    tmp = os.path.join(WORK, f"{uid}_in{os.path.splitext(fname)[1] or '.bin'}")
    with open(tmp, "wb") as f:
        f.write(data)
    # перекодируем в mp3-базу (аудио без картинки)
    try:
        run(["-i", tmp, "-map", "0:a", "-c:a", "libmp3lame", "-b:a", "256k", orig])
    except Exception as e:
        bot.reply_to(message, f"Не распознал аудио: {e}")
        return
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

    sessions[uid] = {
        "orig": orig, "base": orig,
        "title": title or read_tag(orig, "title"),
        "artist": artist or read_tag(orig, "artist"),
        "cover": None, "await": None,
    }
    dur = probe_dur(orig)
    bot.reply_to(message,
                 f"Трек принят ({dur/60:.0f}:{dur%60:02.0f}). Выбери, что сделать 👇",
                 reply_markup=menu())


@bot.message_handler(content_types=["audio"])
def on_audio(message):
    a = message.audio
    accept_audio(message, a.file_id, a.file_name or "audio.mp3",
                 a.title or "", a.performer or "")


@bot.message_handler(content_types=["voice"])
def on_voice(message):
    accept_audio(message, message.voice.file_id, "voice.ogg")


@bot.message_handler(content_types=["document"])
def on_doc(message):
    d = message.document
    ext = os.path.splitext(d.file_name or "")[1].lower()
    if ext in (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".opus", ".wma"):
        accept_audio(message, d.file_id, d.file_name or "audio.mp3")
    else:
        bot.reply_to(message, "Пришли аудиофайл (mp3, wav, m4a, flac…).")


# ------------- обложка и текстовый ввод -------------
@bot.message_handler(content_types=["photo"])
def on_photo(message):
    uid = message.from_user.id
    if uid not in sessions:
        bot.reply_to(message, "Сначала пришли песню.")
        return
    info = bot.get_file(message.photo[-1].file_id)
    data = bot.download_file(info.file_path)
    cov = os.path.join(WORK, f"{uid}_cover.jpg")
    with open(cov, "wb") as f:
        f.write(data)
    # нормализуем в квадрат
    try:
        sq = os.path.join(WORK, f"{uid}_cover_sq.jpg")
        run(["-i", cov, "-vf",
             "scale=600:600:force_original_aspect_ratio=increase,crop=600:600",
             "-q:v", "3", sq])
        sessions[uid]["cover"] = sq
    except Exception:
        sessions[uid]["cover"] = cov
    sessions[uid]["await"] = None
    send_result(message.chat.id, uid, "Обложка добавлена")


@bot.message_handler(func=lambda m: True, content_types=["text"])
def on_text(message):
    uid = message.from_user.id
    txt = message.text.strip()
    if txt.startswith("/start") or txt.startswith("/help"):
        bot.reply_to(message, "Привет! Пришли мне песню (аудио), и я дам кнопки: "
                              "slowed, speed up, 8D, обрезать, обложка, название, исполнитель.")
        return
    if uid not in sessions:
        bot.reply_to(message, "Пришли песню, чтобы начать.")
        return
    s = sessions[uid]
    mode = s.get("await")
    if mode == "title":
        s["title"] = txt
        s["await"] = None
        send_result(message.chat.id, uid, f"Название: {txt}")
    elif mode == "artist":
        s["artist"] = txt
        s["await"] = None
        send_result(message.chat.id, uid, f"Исполнитель: {txt}")
    elif mode == "trim":
        do_trim(message, txt)
    else:
        bot.reply_to(message, "Выбери действие кнопкой ниже 👇", reply_markup=menu())


def parse_time(t):
    t = t.strip()
    if ":" in t:
        parts = [float(x) for x in t.split(":")]
        sec = 0.0
        for p in parts:
            sec = sec * 60 + p
        return sec
    return float(t)


def do_trim(message, txt):
    uid = message.from_user.id
    s = sessions[uid]
    try:
        parts = txt.replace("-", " ").split()
        start = parse_time(parts[0])
        end = parse_time(parts[1])
        assert end > start >= 0
    except Exception:
        bot.reply_to(message, "Формат: начало конец. Пример:  0:15 1:20   (или  15 80)")
        return
    out = new_base(uid)
    try:
        run(["-ss", str(start), "-to", str(end), "-i", s["base"],
             "-map", "0:a", "-c:a", "libmp3lame", "-b:a", "256k", out])
    except Exception as e:
        bot.reply_to(message, f"Не удалось обрезать: {e}")
        return
    _swap_base(s, out)
    s["await"] = None
    send_result(message.chat.id, uid, f"Обрезано: {start:.0f}–{end:.0f} сек")


# ------------- кнопки -------------
@bot.callback_query_handler(func=lambda c: True)
def on_cb(c):
    uid = c.from_user.id
    if uid not in sessions:
        bot.answer_callback_query(c.id, "Сначала пришли песню")
        return
    s = sessions[uid]
    act = c.data
    bot.answer_callback_query(c.id)
    chat = c.message.chat.id
    try:
        if act == "slowed":
            sr = probe_sr(s["base"])
            apply_filter(uid, f"asetrate={int(sr*0.85)},aresample={sr},"
                              f"aecho=0.8:0.85:55:0.3")
            send_result(chat, uid, "🐌 Slowed + reverb")
        elif act == "speed":
            sr = probe_sr(s["base"])
            apply_filter(uid, f"asetrate={int(sr*1.22)},aresample={sr}")
            send_result(chat, uid, "⚡ Speed up (nightcore)")
        elif act == "d8":
            apply_filter(uid, "apulsator=hz=0.08")
            send_result(chat, uid, "🎧 8D audio")
        elif act == "bass":
            apply_filter(uid, "bass=g=8")
            send_result(chat, uid, "🔊 Бас усилен")
        elif act == "trim":
            s["await"] = "trim"
            bot.send_message(chat, "Пришли отрезок: начало конец.\nПример:  0:15 1:20")
        elif act == "cover":
            s["await"] = "cover"
            bot.send_message(chat, "Пришли фото — оно станет обложкой трека.")
        elif act == "title":
            s["await"] = "title"
            bot.send_message(chat, "Пришли новое название трека:")
        elif act == "artist":
            s["await"] = "artist"
            bot.send_message(chat, "Пришли нового исполнителя:")
        elif act == "reset":
            _swap_base(s, s["orig"])
            s["base"] = s["orig"]
            s["cover"] = None
            s["await"] = None
            bot.send_message(chat, "Вернул оригинал.", reply_markup=menu())
        elif act == "send":
            send_result(chat, uid, "✅ Итоговый трек")
    except Exception as e:
        bot.send_message(chat, f"Ошибка: {e}")


def main():
    me = bot.get_me()
    print("=" * 52)
    print(f"  Song-бот @{me.username} запущен.")
    print(f"  ffmpeg:  {FFMPEG}")
    print("  Закрой окно, чтобы остановить.")
    print("=" * 52)
    log("Жду песню…")
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=30)
        except Exception as e:
            log(f"Сбой: {e}. Переподключаюсь через 5 сек…")
            time.sleep(5)


if __name__ == "__main__":
    main()
