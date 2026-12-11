# -*- coding: utf-8 -*-
"""
Telegram-бот для редактирования песен (ffmpeg).

Эффекты (накладываются друг на друга), настройки, экспорт и УМНАЯ СКЛЕЙКА двух треков.

Кнопки:
  🐌 Slowed · ⚡ Speed up · 🎧 8D · 🔊 Бас · 🌊 Reverb
  📈 Громкость (нормализация) · 🎚 Fade in/out · ✂️ Обрезать
  🖼 Обложка · 📝 Название · 🎤 Исполнитель
  🔗 Склеить (умная склейка: подбор темпа + кроссфейд)
  ⚙️ Сила эффекта · ♻️ Сброс
  🎙 В голосовое · ⭕ Кружок · ✅ Прислать

Требования:
  pip install pyTelegramBotAPI         (обязательно)
  pip install librosa                  (необязательно — для авто-подбора темпа при склейке)
  ffmpeg + ffprobe в PATH              (обязательно)
"""

import os
import sys
import time
import shutil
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

# librosa — опционально (умный бит-мэтчинг)
try:
    import librosa
    import numpy as _np
    HAVE_LIBROSA = True
except Exception:
    HAVE_LIBROSA = False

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

cfg = configparser.ConfigParser()
if os.path.exists(CONFIG_PATH):
    cfg.read(CONFIG_PATH, encoding="utf-8")
TOKEN = cfg.get("telegram", "token", fallback="").strip()
if not TOKEN or "ВСТАВЬ" in TOKEN:
    die("Укажи токен бота в config.ini (секция [telegram], token)")
if not FFMPEG:
    FFMPEG = cfg.get("tools", "ffmpeg", fallback="").strip() or None
if not FFPROBE:
    FFPROBE = cfg.get("tools", "ffprobe", fallback="").strip() or None
if not FFMPEG or not FFPROBE:
    die("Не найден ffmpeg/ffprobe. Установи ffmpeg и добавь в PATH, "
        "или пропиши пути в config.ini [tools].")

bot = telebot.TeleBot(TOKEN, parse_mode=None)
sessions = {}


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}")


# ------- пресеты силы эффекта -------
INT = {
    "слабая":  {"slow": 0.92, "fast": 1.12, "bass": 5,  "rev": (0.8, 0.88, 500, 0.25), "pan": 0.05},
    "средняя": {"slow": 0.85, "fast": 1.22, "bass": 8,  "rev": (0.8, 0.90, 800, 0.40), "pan": 0.08},
    "сильная": {"slow": 0.78, "fast": 1.35, "bass": 12, "rev": (0.85, 0.92, 1200, 0.5), "pan": 0.12},
}
INT_ORDER = ["слабая", "средняя", "сильная"]


# ------- ffmpeg helpers -------
def run(args):
    p = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *args],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[-400:])


def probe_sr(path):
    try:
        p = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0",
                            "-show_entries", "stream=sample_rate", "-of", "default=nk=1:nw=1", path],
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
        p = subprocess.run([FFPROBE, "-v", "error", "-show_entries", f"format_tags={key}",
                            "-of", "default=nk=1:nw=1", path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return p.stdout.decode("utf-8", "replace").strip()
    except Exception:
        return ""


def tmpname(uid, ext=".mp3"):
    return os.path.join(WORK, f"{uid}_{int(time.time()*1000)}{ext}")


def _swap_base(s, out):
    old = s.get("base")
    s["base"] = out
    if old and old != out and os.path.exists(old) and old != s.get("orig"):
        try:
            os.remove(old)
        except OSError:
            pass


def apply_filter(uid, af):
    s = sessions[uid]
    out = tmpname(uid)
    run(["-i", s["base"], "-map", "0:a", "-af", af, "-c:a", "libmp3lame", "-b:a", "256k", out])
    _swap_base(s, out)


def cur_int(uid):
    return INT[sessions[uid].get("intensity", "средняя")]


# ------- рендер и отправка -------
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
        run(["-i", s["cover"], "-vf",
             "scale=320:320:force_original_aspect_ratio=increase,crop=320:320", "-q:v", "4", t])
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
    kw = dict(caption=cap, title=s.get("title") or None,
              performer=s.get("artist") or None, reply_markup=menu(uid))
    try:
        with open(out, "rb") as f:
            if th:
                with open(th, "rb") as tf:
                    bot.send_audio(chat_id, f, thumbnail=tf, **kw)
            else:
                bot.send_audio(chat_id, f, **kw)
    except TypeError:
        with open(out, "rb") as f:
            bot.send_audio(chat_id, f, **kw)


# ------- меню -------
def menu(uid=None):
    inten = sessions.get(uid, {}).get("intensity", "средняя") if uid else "средняя"
    m = types.InlineKeyboardMarkup(row_width=2)
    B = types.InlineKeyboardButton
    m.add(B("🐌 Slowed", callback_data="slowed"), B("⚡ Speed up", callback_data="speed"))
    m.add(B("🎧 8D", callback_data="d8"), B("🔊 Бас", callback_data="bass"))
    m.add(B("🌊 Reverb", callback_data="reverb"), B("📈 Громкость", callback_data="norm"))
    m.add(B("🎚 Fade in/out", callback_data="fade"), B("✂️ Обрезать", callback_data="trim"))
    m.add(B("🖼 Обложка", callback_data="cover"), B("📝 Название", callback_data="title"))
    m.add(B("🎤 Исполнитель", callback_data="artist"), B("🔗 Склеить", callback_data="merge"))
    m.add(B(f"⚙️ Сила: {inten}", callback_data="intensity"), B("♻️ Сброс", callback_data="reset"))
    m.add(B("🎙 В голосовое", callback_data="voice"), B("⭕ Кружок", callback_data="note"))
    m.add(B("✅ Прислать", callback_data="send"))
    return m


# ------- приём аудио -------
def download_as_mp3(uid, file_id, fname):
    info = bot.get_file(file_id)          # кидает исключение, если >20 МБ
    data = bot.download_file(info.file_path)
    tmp = os.path.join(WORK, f"{uid}_dl{os.path.splitext(fname)[1] or '.bin'}")
    with open(tmp, "wb") as f:
        f.write(data)
    out = tmpname(uid)
    try:
        run(["-i", tmp, "-map", "0:a", "-c:a", "libmp3lame", "-b:a", "256k", out])
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return out


def handle_incoming_audio(message, file_id, fname, title="", artist=""):
    uid = message.from_user.id
    # идёт склейка — это второй трек
    if uid in sessions and sessions[uid].get("await") == "merge2":
        try:
            second = download_as_mp3(uid, file_id, fname)
        except Exception as e:
            bot.reply_to(message, f"Файл не принят (лимит ~20 МБ): {e}")
            return
        do_merge(message, second)
        return
    # новый трек
    try:
        orig = download_as_mp3(uid, file_id, fname)
    except Exception as e:
        bot.reply_to(message, f"Файл слишком большой или недоступен (лимит ботов ~20 МБ). {e}")
        return
    base = os.path.join(WORK, f"{uid}_orig.mp3")
    shutil.move(orig, base)
    sessions[uid] = {
        "orig": base, "base": base,
        "title": title or read_tag(base, "title"),
        "artist": artist or read_tag(base, "artist"),
        "cover": None, "await": None, "intensity": "средняя",
    }
    dur = probe_dur(base)
    bot.reply_to(message, f"Трек принят ({int(dur//60)}:{int(dur % 60):02d}). Выбери действие 👇",
                 reply_markup=menu(uid))


@bot.message_handler(content_types=["audio"])
def on_audio(message):
    a = message.audio
    handle_incoming_audio(message, a.file_id, a.file_name or "audio.mp3",
                          a.title or "", a.performer or "")


@bot.message_handler(content_types=["voice"])
def on_voice_msg(message):
    handle_incoming_audio(message, message.voice.file_id, "voice.ogg")


@bot.message_handler(content_types=["document"])
def on_doc(message):
    d = message.document
    ext = os.path.splitext(d.file_name or "")[1].lower()
    if ext in (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".opus", ".wma"):
        handle_incoming_audio(message, d.file_id, d.file_name or "audio.mp3")
    else:
        bot.reply_to(message, "Пришли аудиофайл (mp3, wav, m4a, flac…).")


# ------- обложка / текст -------
@bot.message_handler(content_types=["photo"])
def on_photo(message):
    uid = message.from_user.id
    if uid not in sessions:
        bot.reply_to(message, "Сначала пришли песню.")
        return
    info = bot.get_file(message.photo[-1].file_id)
    data = bot.download_file(info.file_path)
    cov = os.path.join(WORK, f"{uid}_cover_raw.jpg")
    with open(cov, "wb") as f:
        f.write(data)
    sq = os.path.join(WORK, f"{uid}_cover.jpg")
    try:
        run(["-i", cov, "-vf",
             "scale=600:600:force_original_aspect_ratio=increase,crop=600:600", "-q:v", "3", sq])
        sessions[uid]["cover"] = sq
    except Exception:
        sessions[uid]["cover"] = cov
    sessions[uid]["await"] = None
    send_result(message.chat.id, uid, "Обложка добавлена")


@bot.message_handler(func=lambda m: True, content_types=["text"])
def on_text(message):
    uid = message.from_user.id
    txt = (message.text or "").strip()
    if txt.startswith("/start") or txt.startswith("/help"):
        extra = "✅ умная склейка с подбором темпа включена" if HAVE_LIBROSA \
            else "ℹ️ склейка работает; для авто-подбора темпа установи librosa (install_ai.bat)"
        bot.reply_to(message, "Привет! Пришли песню (аудио) — дам кнопки: slowed, speed up, 8D, "
                              "бас, reverb, громкость, fade, обрезка, обложка, название, "
                              f"исполнитель, склейка, голосовое, кружок.\n{extra}")
        return
    if uid not in sessions:
        bot.reply_to(message, "Пришли песню, чтобы начать.")
        return
    s = sessions[uid]
    mode = s.get("await")
    if mode == "title":
        s["title"] = txt; s["await"] = None
        send_result(message.chat.id, uid, f"Название: {txt}")
    elif mode == "artist":
        s["artist"] = txt; s["await"] = None
        send_result(message.chat.id, uid, f"Исполнитель: {txt}")
    elif mode == "trim":
        do_trim(message, txt)
    else:
        bot.reply_to(message, "Выбери действие кнопкой 👇", reply_markup=menu(uid))


def parse_time(t):
    t = t.strip()
    if ":" in t:
        sec = 0.0
        for p in t.split(":"):
            sec = sec * 60 + float(p)
        return sec
    return float(t)


def do_trim(message, txt):
    uid = message.from_user.id
    s = sessions[uid]
    try:
        parts = txt.replace("-", " ").split()
        start, end = parse_time(parts[0]), parse_time(parts[1])
        assert end > start >= 0
    except Exception:
        bot.reply_to(message, "Формат: начало конец. Пример:  0:15 1:20  (или 15 80)")
        return
    out = tmpname(uid)
    try:
        run(["-ss", str(start), "-to", str(end), "-i", s["base"],
             "-map", "0:a", "-c:a", "libmp3lame", "-b:a", "256k", out])
    except Exception as e:
        bot.reply_to(message, f"Не удалось обрезать: {e}")
        return
    _swap_base(s, out); s["await"] = None
    send_result(message.chat.id, uid, f"Обрезано: {int(start)}–{int(end)} сек")


# ------- умная склейка -------
def detect_bpm(path):
    if not HAVE_LIBROSA:
        return None
    try:
        y, sr = librosa.load(path, mono=True, duration=90)
        tempo, _ = librosa.beat.beat_track(y=y, sr=sr)
        t = float(_np.ravel(tempo)[0])
        return t if 40 < t < 220 else None
    except Exception:
        return None


def do_merge(message, second_path):
    uid = message.from_user.id
    s = sessions[uid]
    a = s["base"]
    b = second_path
    info = []
    bfix = b
    ba, bb = detect_bpm(a), detect_bpm(b)
    if ba and bb:
        factor = ba / bb
        if 0.5 <= factor <= 2.0 and abs(factor - 1) > 0.02:
            tmp = tmpname(uid)
            try:
                run(["-i", b, "-filter:a", f"atempo={factor:.4f}",
                     "-c:a", "libmp3lame", "-b:a", "256k", tmp])
                bfix = tmp
                info.append(f"темп 2-го {bb:.0f}→{ba:.0f} BPM")
            except Exception:
                info.append(f"BPM {ba:.0f}/{bb:.0f}")
        else:
            info.append(f"BPM {ba:.0f}/{bb:.0f}, подгон не нужен")
    elif not HAVE_LIBROSA:
        info.append("без бит-мэтчинга (нет librosa)")

    da, db = probe_dur(a), probe_dur(bfix)
    xf = max(2.0, min(6.0, da / 2, db / 2))
    out = tmpname(uid)
    try:
        run(["-i", a, "-i", bfix,
             "-filter_complex", f"[0:a][1:a]acrossfade=d={xf:.1f}:c1=tri:c2=tri",
             "-c:a", "libmp3lame", "-b:a", "256k", out])
    except Exception as e:
        bot.send_message(message.chat.id, f"Не удалось склеить: {e}")
        s["await"] = None
        return
    _swap_base(s, out)
    s["await"] = None
    if b != s["orig"] and os.path.exists(b):
        try:
            os.remove(b)
        except OSError:
            pass
    note = "🔗 Склеено (" + (" · ".join(info) if info else f"кроссфейд {xf:.0f} сек") + ")"
    send_result(message.chat.id, uid, note)


# ------- экспорт: голосовое / кружок -------
def export_voice(chat_id, uid):
    s = sessions[uid]
    out = os.path.join(WORK, f"{uid}_voice.ogg")
    run(["-i", s["base"], "-c:a", "libopus", "-b:a", "64k", "-vbr", "on", out])
    with open(out, "rb") as f:
        bot.send_voice(chat_id, f)


def export_note(chat_id, uid):
    s = sessions[uid]
    dur = min(probe_dur(s["base"]), 59.5)
    out = os.path.join(WORK, f"{uid}_note.mp4")
    if s.get("cover"):
        vin = ["-loop", "1", "-i", s["cover"]]
        vf = "scale=384:384:force_original_aspect_ratio=increase,crop=384:384,format=yuv420p"
    else:
        vin = ["-f", "lavfi", "-i", "color=c=0x202020:s=384x384"]
        vf = "format=yuv420p"
    run([*vin, "-i", s["base"], "-t", f"{dur:.1f}", "-vf", vf,
         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "128k", "-shortest", out])
    with open(out, "rb") as f:
        bot.send_video_note(chat_id, f)
    if dur < probe_dur(s["base"]):
        bot.send_message(chat_id, "Кружок обрезан до 60 сек (ограничение Telegram).")


# ------- кнопки -------
@bot.callback_query_handler(func=lambda c: True)
def on_cb(c):
    uid = c.from_user.id
    if uid not in sessions:
        bot.answer_callback_query(c.id, "Сначала пришли песню")
        return
    s = sessions[uid]
    act = c.data
    chat = c.message.chat.id
    bot.answer_callback_query(c.id)
    try:
        if act == "slowed":
            sr = probe_sr(s["base"]); p = cur_int(uid)
            r = p["rev"]
            apply_filter(uid, f"asetrate={int(sr*p['slow'])},aresample={sr},"
                              f"aecho={r[0]}:{r[1]}:{r[2]}:{r[3]}")
            send_result(chat, uid, "🐌 Slowed + reverb")
        elif act == "speed":
            sr = probe_sr(s["base"]); p = cur_int(uid)
            apply_filter(uid, f"asetrate={int(sr*p['fast'])},aresample={sr}")
            send_result(chat, uid, "⚡ Speed up")
        elif act == "d8":
            apply_filter(uid, f"apulsator=hz={cur_int(uid)['pan']}")
            send_result(chat, uid, "🎧 8D audio")
        elif act == "bass":
            apply_filter(uid, f"bass=g={cur_int(uid)['bass']}")
            send_result(chat, uid, "🔊 Бас усилен")
        elif act == "reverb":
            r = cur_int(uid)["rev"]
            apply_filter(uid, f"aecho={r[0]}:{r[1]}:{r[2]}:{r[3]}")
            send_result(chat, uid, "🌊 Reverb")
        elif act == "norm":
            apply_filter(uid, "loudnorm=I=-14:TP=-1.5:LRA=11")
            send_result(chat, uid, "📈 Громкость выровнена")
        elif act == "fade":
            dur = probe_dur(s["base"])
            if dur < 5:
                bot.send_message(chat, "Трек слишком короткий для fade.")
            else:
                apply_filter(uid, f"afade=t=in:st=0:d=2,afade=t=out:st={dur-3:.2f}:d=3")
                send_result(chat, uid, "🎚 Fade in/out")
        elif act == "trim":
            s["await"] = "trim"
            bot.send_message(chat, "Пришли отрезок: начало конец.\nПример:  0:15 1:20")
        elif act == "cover":
            s["await"] = "cover"
            bot.send_message(chat, "Пришли фото — станет обложкой.")
        elif act == "title":
            s["await"] = "title"
            bot.send_message(chat, "Пришли новое название:")
        elif act == "artist":
            s["await"] = "artist"
            bot.send_message(chat, "Пришли нового исполнителя:")
        elif act == "merge":
            s["await"] = "merge2"
            tip = "Бот сам подберёт темп и сделает плавный переход." if HAVE_LIBROSA \
                else "Будет плавный кроссфейд (для подбора темпа установи librosa)."
            bot.send_message(chat, "Пришли ВТОРОЙ трек — приклею его к текущему.\n" + tip)
        elif act == "intensity":
            cur = s.get("intensity", "средняя")
            s["intensity"] = INT_ORDER[(INT_ORDER.index(cur) + 1) % len(INT_ORDER)]
            try:
                bot.edit_message_reply_markup(chat, c.message.message_id, reply_markup=menu(uid))
            except Exception:
                bot.send_message(chat, f"Сила эффекта: {s['intensity']}", reply_markup=menu(uid))
        elif act == "reset":
            _swap_base(s, s["orig"]); s["base"] = s["orig"]
            s["cover"] = None; s["await"] = None
            bot.send_message(chat, "Вернул оригинал.", reply_markup=menu(uid))
        elif act == "voice":
            export_voice(chat, uid)
        elif act == "note":
            export_note(chat, uid)
        elif act == "send":
            send_result(chat, uid, "✅ Итоговый трек")
    except Exception as e:
        bot.send_message(chat, f"Ошибка: {e}")


def main():
    me = bot.get_me()
    print("=" * 54)
    print(f"  Song-бот @{me.username} запущен.")
    print(f"  ffmpeg: {FFMPEG}")
    print(f"  Умный бит-мэтчинг (librosa): {'ВКЛ' if HAVE_LIBROSA else 'выкл'}")
    print("  Закрой окно, чтобы остановить.")
    print("=" * 54)
    log("Жду песню…")
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=30)
        except Exception as e:
            log(f"Сбой: {e}. Переподключаюсь через 5 сек…")
            time.sleep(5)


if __name__ == "__main__":
    main()
