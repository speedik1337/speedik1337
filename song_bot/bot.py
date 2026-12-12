# -*- coding: utf-8 -*-
"""
Telegram-бот: редактор песен (ffmpeg).

Эффекты (накладываются друг на друга), эквалайзер, минус/акапелла (нейросеть Demucs),
обрезка, теги и обложка, склейка и мэшап, экспорт в голосовое/кружок,
текст песни (база LRCLIB + распознавание по голосу через Whisper — любой язык).

Требования:
  pip install pyTelegramBotAPI         (обязательно)
  ffmpeg + ffprobe в PATH              (обязательно)
  pip install librosa                  (необязательно — подбор темпа при склейке)
  Demucs   — install_vocals.bat        (необязательно — чистый минус/акапелла)
  Whisper  — install_lyrics.bat        (необязательно — текст по голосу, узбекский и др.)
"""

import os
import re
import sys
import json
import time
import html
import shutil
import threading
import subprocess
import configparser
import urllib.parse
import urllib.request
from datetime import datetime

try:
    import telebot
    from telebot import types
except ImportError:
    print("Нет библиотеки pyTelegramBotAPI.  Установи:  pip install pyTelegramBotAPI")
    input("Enter для выхода...")
    sys.exit(1)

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
TRANSCRIBE = os.path.join(HERE, "transcribe.py")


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

WHISPER_MODEL = cfg.get("lyrics", "model", fallback="small").strip() or "small"
WHISPER_LANG = cfg.get("lyrics", "language", fallback="").strip()
WHISPER_BEAM = cfg.get("lyrics", "beam", fallback="3").strip() or "3"


def find_python_with(module, *cfg_keys):
    """Ищем Python, в котором установлен модуль (обычно отдельный Python 3.12)."""
    cands = []
    for sec, key in cfg_keys:
        v = cfg.get(sec, key, fallback="").strip().strip('"')
        if v:
            cands.append([v])
    cands += [["py", "-3.12"], [r"C:\Python312\python.exe"], [sys.executable]]
    for c in cands:
        try:
            p = subprocess.run(c + ["-c", f"import {module}"], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=180)
            if p.returncode == 0:
                return c
        except Exception:
            pass
    return None


DEMUCS = find_python_with("demucs", ("vocals", "python"))
WHISPER = find_python_with("faster_whisper", ("lyrics", "python"), ("vocals", "python"))

bot = telebot.TeleBot(TOKEN, parse_mode=None, num_threads=4)
sessions = {}
esc = html.escape


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}")


INT = {
    "слабая":  {"slow": 0.92, "fast": 1.12, "bass": 5,  "rev": (0.8, 0.88, 500, 0.25), "pan": 0.05},
    "средняя": {"slow": 0.85, "fast": 1.22, "bass": 8,  "rev": (0.8, 0.90, 800, 0.40), "pan": 0.08},
    "сильная": {"slow": 0.78, "fast": 1.35, "bass": 12, "rev": (0.85, 0.92, 1200, 0.5), "pan": 0.12},
}
INT_ORDER = ["слабая", "средняя", "сильная"]
XF = {"короткий": 3.0, "средний": 6.0, "длинный": 10.0}
XF_ORDER = ["короткий", "средний", "длинный"]
# быстрый, но качественный mp3
MP3 = ["-c:a", "libmp3lame", "-b:a", "256k", "-compression_level", "7"]
locks = {}


def ulock(uid):
    return locks.setdefault(uid, threading.Lock())


# ======================= ffmpeg =======================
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


def _rm(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _swap_base(s, out):
    old = s.get("base")
    s["base"] = out
    st = s.get("stems") or {}
    if old and old != out and old != s.get("orig") and old != st.get("src"):
        _rm(old)


def apply_filter(uid, af):
    s = sessions[uid]
    out = tmpname(uid)
    run(["-i", s["base"], "-map", "0:a", "-af", af, *MP3, out])
    _swap_base(s, out)


def apply_first_working(uid, variants, extra_out=None):
    """Пробует фильтры по очереди, пока один не сработает (разные версии ffmpeg)."""
    s = sessions[uid]
    last = None
    for af in variants:
        out = tmpname(uid)
        try:
            run(["-i", s["base"], "-map", "0:a", "-af", af, *(extra_out or []),
                 *MP3, out])
            _swap_base(s, out)
            return
        except Exception as e:
            last = e
            log(f"Фильтр не сработал, пробую другой: {af}\n   причина: {str(e).strip()[-300:]}")
            _rm(out)
    raise RuntimeError(f"ни один вариант фильтра не подошёл: {last}")


def pitch_variants(sr, k, tail=""):
    """Изменение скорости вместе с тоном (как slowed/nightcore), несколько способов."""
    t = ("," + tail) if tail else ""
    return [
        f"asetrate={int(sr*k)},aresample={sr}{t}",
        f"aresample={sr},asetrate=r={int(sr*k)},aresample=osr={sr}{t}",
        f"rubberband=tempo={k}:pitch={k}{t}",
        f"atempo={k}{t}",   # последний шанс: меняет скорость без тона
    ]


def cur_int(uid):
    return INT[sessions[uid].get("intensity", "средняя")]


# ======================= эффекты =======================
FX_NAMES = ("slowed", "speed", "d8", "bass", "reverb", "norm",
            "eq_bass", "eq_voice", "eq_treble", "minus", "vocals")


def do_effect(uid, name):
    s = sessions[uid]
    p = cur_int(uid)
    if name == "slowed":
        sr = probe_sr(s["base"]); r = p["rev"]
        apply_first_working(uid, pitch_variants(sr, p["slow"], f"aecho={r[0]}:{r[1]}:{r[2]}:{r[3]}"),
                            ["-ar", str(sr)])
        return "Slowed"
    if name == "speed":
        sr = probe_sr(s["base"])
        apply_first_working(uid, pitch_variants(sr, p["fast"]), ["-ar", str(sr)])
        return "Speed up"
    if name == "d8":
        apply_filter(uid, f"apulsator=hz={p['pan']}"); return "8D"
    if name == "bass":
        apply_filter(uid, f"bass=g={p['bass']}"); return "Бас"
    if name == "reverb":
        r = p["rev"]; apply_filter(uid, f"aecho={r[0]}:{r[1]}:{r[2]}:{r[3]}"); return "Reverb"
    if name == "norm":
        apply_filter(uid, "loudnorm=I=-14:TP=-1.5:LRA=11"); return "Громкость"
    if name == "eq_bass":
        apply_filter(uid, "equalizer=f=80:t=q:w=1:g=6,equalizer=f=250:t=q:w=1:g=3"); return "EQ · басы"
    if name == "eq_voice":
        apply_filter(uid, "equalizer=f=2500:t=q:w=1.5:g=5,equalizer=f=150:t=q:w=1:g=-3"); return "EQ · голос"
    if name == "eq_treble":
        apply_filter(uid, "treble=g=6,equalizer=f=8000:t=q:w=1:g=4"); return "EQ · высокие"
    if name in ("minus", "vocals") and DEMUCS:
        demucs_apply(uid, "no_vocals" if name == "minus" else "vocals")
        return "Минус" if name == "minus" else "Акапелла"
    if name == "vocals":
        return "NO_DEMUCS"
    if name == "minus":
        apply_first_working(uid, [
            "aformat=channel_layouts=stereo,pan=stereo|c0=0.5*c0-0.5*c1|c1=0.5*c1-0.5*c0",
            "aformat=channel_layouts=stereo,pan=stereo|FL=0.5*FL-0.5*FR|FR=0.5*FR-0.5*FL",
            "aformat=channel_layouts=stereo,stereotools=mlev=0.015625",
            "aformat=channel_layouts=stereo,extrastereo=m=-1",
        ])
        return "Минус (простой метод)"
    return None


# ======================= Demucs: голос / музыка =======================
def separate(uid, src):
    """Разделяет src на голос и музыку. Результат кешируется в сессии.
    Один пользователь — одно разделение за раз (повторный вызов ждёт и берёт кеш)."""
    with ulock(uid):
        s = sessions[uid]
        st = s.get("stems")
        if st and st["src"] == src and os.path.exists(st["vocals"]) and os.path.exists(st["no_vocals"]):
            return st
        outdir = os.path.join(WORK, f"{uid}_sep")
        shutil.rmtree(outdir, ignore_errors=True)
        name = f"{uid}_sepin"
        inp = os.path.join(WORK, name + ".wav")
        run(["-i", src, "-ac", "2", "-ar", "44100", inp])
        log("Demucs: отделяю вокал…")
        s["progress"] = 0
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.Popen(DEMUCS + ["-m", "demucs", "--two-stems=vocals", "-n", "htdemucs",
                                       "--overlap", "0.1", "-o", outdir, inp],
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
        tail = read_progress(p.stderr, s)
        p.wait()
        _rm(inp)
        folder = os.path.join(outdir, "htdemucs", name)
        if p.returncode != 0 or not os.path.exists(os.path.join(folder, "no_vocals.wav")):
            raise RuntimeError("Demucs не смог обработать трек: " + tail[-600:])
        st = {"src": src,
              "no_vocals": os.path.join(folder, "no_vocals.wav"),
              "vocals": os.path.join(folder, "vocals.wav")}
        s["stems"] = st
        s["progress"] = 100
        return st


def read_progress(stream, s):
    """Читает вывод нейросети, вытаскивает проценты (100%|███ или PROG:45) в s['progress']."""
    buf, tail = b"", ""
    while True:
        ch = stream.read(1)
        if not ch:
            break
        if ch in (b"\r", b"\n"):
            line = buf.decode("utf-8", "replace")
            buf = b""
            m = re.search(r"PROG:(\d+)", line) or re.search(r"(\d{1,3})%\|", line)
            if m:
                s["progress"] = min(99, int(m.group(1)))
            elif line.strip():
                tail = (tail + "\n" + line)[-2000:]
        else:
            buf += ch
    return tail


def prefetch_stems(uid):
    """Начинаем отделять голос заранее (когда открыли раздел «Вокал»)."""
    s = sessions.get(uid)
    if not (DEMUCS and s) or ulock(uid).locked():
        return
    st = s.get("stems")
    src = st["src"] if st and s["base"] in (st.get("out_no_vocals"), st.get("out_vocals")) else s["base"]
    if st and st["src"] == src:
        return

    def job():
        try:
            separate(uid, src)
        except Exception as e:
            log(f"Предзагрузка Demucs не удалась: {e}")
    threading.Thread(target=job, daemon=True).start()


def demucs_apply(uid, stem):
    """stem: 'no_vocals' (минус) или 'vocals' (акапелла)."""
    s = sessions[uid]
    st = s.get("stems")
    # если текущий трек — результат прошлого разделения, берём исходник оттуда
    if st and s["base"] in (st.get("out_no_vocals"), st.get("out_vocals")):
        src = st["src"]
    else:
        src = s["base"]
    st = separate(uid, src)
    out = tmpname(uid)
    run(["-i", st[stem], *MP3, out])
    old = s["base"]
    s["base"] = out
    if old not in (st["src"], s.get("orig"), out):
        _rm(old)
    st["out_" + stem] = out


# ======================= отправка результата =======================
def render(uid):
    s = sessions[uid]
    out = os.path.join(WORK, f"{uid}_final.mp3")
    args = ["-i", s["base"]]
    maps = ["-map", "0:a"]
    if s.get("cover"):
        args += ["-i", s["cover"]]
        maps = ["-map", "0:a", "-map", "1:0", "-c:v", "mjpeg",
                "-metadata:s:v", "title=Album cover", "-disposition:v", "attached_pic"]
    args += maps + ["-c:a", "copy", "-id3v2_version", "3"]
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
    if s.get("thumb_src") == s["cover"] and os.path.exists(t):
        return t
    try:
        run(["-i", s["cover"], "-vf",
             "scale=320:320:force_original_aspect_ratio=increase,crop=320:320", "-q:v", "4", t])
        s["thumb_src"] = s["cover"]
        return t if os.path.getsize(t) < 190000 else None
    except Exception:
        return None


def fmt_dur(sec):
    sec = int(sec or 0)
    return f"{sec // 60}:{sec % 60:02d}"


def track_line(uid):
    s = sessions[uid]
    t = s.get("title") or "Без названия"
    a = s.get("artist")
    return f"🎧 <b>{esc(t)}</b>" + (f"\n{esc(a)}" if a else "")


def caption(uid, note=""):
    s = sessions[uid]
    applied = s.get("applied") or []
    chain = " → ".join(applied[-5:]) if applied else "оригинал"
    lines = [track_line(uid),
             f"<blockquote>⏱ {fmt_dur(probe_dur(s['base']))}   ·   {esc(chain)}</blockquote>"]
    if note:
        lines.append(note)
    return "\n".join(lines)


def drop_old_menu(uid):
    """Убираем кнопки у прошлого сообщения, чтобы в чате было аккуратно."""
    s = sessions.get(uid) or {}
    mm = s.get("menu_msg")
    if mm:
        try:
            bot.edit_message_reply_markup(mm[0], mm[1], reply_markup=None)
        except Exception:
            pass
        s["menu_msg"] = None


def send_result(chat_id, uid, note="", keyboard=True):
    try:
        out = render(uid)
    except Exception as e:
        bot.send_message(chat_id, f"Не удалось обработать: {e}")
        return
    s = sessions[uid]
    drop_old_menu(uid)
    th = thumb_for(uid)
    kw = dict(caption=caption(uid, note), parse_mode="HTML",
              title=s.get("title") or None, performer=s.get("artist") or None,
              reply_markup=menu(uid) if keyboard else None)
    msg = None
    try:
        with open(out, "rb") as f:
            if th:
                with open(th, "rb") as tf:
                    msg = bot.send_audio(chat_id, f, thumbnail=tf, **kw)
            else:
                msg = bot.send_audio(chat_id, f, **kw)
    except TypeError:
        with open(out, "rb") as f:
            msg = bot.send_audio(chat_id, f, **kw)
    if msg is not None and keyboard:
        s["menu_msg"] = (chat_id, msg.message_id)


def bar(pct, n=10):
    k = max(0, min(n, round(pct / 100 * n)))
    return "▰" * k + "▱" * (n - k) + f"  {pct}%"


class Busy:
    """Сообщение «обрабатываю…» (с полоской прогресса), которое само удаляется."""
    def __init__(self, chat, text="⏳ Обрабатываю…", action="upload_audio", uid=None):
        self.chat, self.text, self.action, self.uid = chat, text, action, uid
        self.msg, self.stop = None, threading.Event()

    def _watch(self):
        last = None
        while not self.stop.wait(2.5):
            s = sessions.get(self.uid) or {}
            pct = s.get("progress")
            try:
                bot.send_chat_action(self.chat, self.action)
                if pct is not None and pct != last and self.msg:
                    bot.edit_message_text(f"{self.text}\n<code>{bar(pct)}</code>", self.chat,
                                          self.msg.message_id, parse_mode="HTML")
                    last = pct
            except Exception:
                pass

    def __enter__(self):
        if self.uid in sessions:
            sessions[self.uid]["progress"] = None
        try:
            self.msg = bot.send_message(self.chat, self.text, parse_mode="HTML")
            bot.send_chat_action(self.chat, self.action)
        except Exception:
            pass
        threading.Thread(target=self._watch, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        if self.uid in sessions:
            sessions[self.uid]["progress"] = None
        if self.msg:
            try:
                bot.delete_message(self.chat, self.msg.message_id)
            except Exception:
                pass
        return False


# ======================= меню =======================
def btn(t, d, style=None):
    if style:
        try:
            return types.InlineKeyboardButton(t, callback_data=d, style=style)
        except TypeError:       # старая версия библиотеки — без цвета
            pass
    return types.InlineKeyboardButton(t, callback_data=d)


def kb(rows):
    """rows: [[(текст, данные[, цвет]), ...], ...]   цвет: primary / success / danger"""
    m = types.InlineKeyboardMarkup()
    for row in rows:
        m.row(*[btn(*b) for b in row])
    return m


BACK = ("‹  Назад", "n:main")


def menu(uid=None, page="main"):
    s = sessions.get(uid, {}) if uid else {}
    if page == "fx":
        return kb([
            [("🐌 Slowed", "fx:slowed"), ("⚡ Speed up", "fx:speed"), ("🎧 8D", "fx:d8")],
            [("🔊 Бас", "fx:bass"), ("🌊 Reverb", "fx:reverb"), ("📈 Громче", "fx:norm")],
            [("EQ басы", "fx:eq_bass"), ("EQ голос", "fx:eq_voice"), ("EQ высокие", "fx:eq_treble")],
            [(f"Сила  ·  {s.get('intensity', 'средняя')}", "o:int")],
            [BACK],
        ])
    if page == "vocal":
        return kb([
            [("🎹  Минус — без голоса", "fx:minus", "primary")],
            [("🎙  Акапелла — только голос", "fx:vocals", "primary")],
            [BACK],
        ])
    if page == "merge":
        return kb([
            [("Склеить подряд", "m:merge", "primary"), ("Мэшап внахлёст", "m:mash", "primary")],
            [(f"Переход  ·  {s.get('xf', 'средний')}", "o:xf")],
            [BACK],
        ])
    if page == "tags":
        return kb([
            [("📝  Название", "t:title"), ("👤  Исполнитель", "t:artist")],
            [("🖼  Обложка", "t:cover")],
            [BACK],
        ])
    if page == "export":
        return kb([
            [("🎙  Голосовое", "x:voice", "primary"), ("⭕  Кружок", "x:note", "primary")],
            [BACK],
        ])
    return kb([
        [("🎚  Эффекты", "n:fx"), ("🎤  Вокал", "n:vocal")],
        [("✂️  Обрезать", "do:trim"), ("📜  Текст", "do:lyrics")],
        [("🔗  Склейка", "n:merge"), ("🏷  Теги", "n:tags")],
        [("📤  Экспорт", "n:export"), ("↺  Сброс", "do:reset")],
        [("✓  Готово", "do:done", "success")],
    ])


def show_page(c, uid, page):
    try:
        bot.edit_message_reply_markup(c.message.chat.id, c.message.message_id,
                                      reply_markup=menu(uid, page))
    except Exception as e:
        if "not modified" not in str(e):
            log(f"Не смог обновить меню: {e}")


def prompt(chat, uid, text, mode):
    sessions[uid]["await"] = mode
    bot.send_message(chat, text, parse_mode="HTML",
                     reply_markup=kb([[("Отмена", "do:cancel", "danger")]]))


# ======================= приём аудио =======================
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".opus", ".wma")


def download_as_mp3(uid, file_id, fname):
    info = bot.get_file(file_id)
    data = bot.download_file(info.file_path)
    tmp = os.path.join(WORK, f"{uid}_dl{os.path.splitext(fname)[1] or '.bin'}")
    with open(tmp, "wb") as f:
        f.write(data)
    out = tmpname(uid)
    try:
        run(["-i", tmp, "-map", "0:a", *MP3, out])
    finally:
        _rm(tmp)
    return out


def handle_incoming_audio(message, file_id, fname, title="", artist=""):
    uid = message.from_user.id
    chat = message.chat.id
    pending = sessions.get(uid, {}).get("await")
    if uid in sessions and pending in ("merge2", "mash2"):
        with Busy(chat, "⏳ Склеиваю…"):
            try:
                second = download_as_mp3(uid, file_id, fname)
            except Exception as e:
                bot.reply_to(message, f"Файл не принят (лимит ~20 МБ): {e}")
                return
            do_merge(message, second, "mash" if pending == "mash2" else "merge")
        return
    try:
        orig = download_as_mp3(uid, file_id, fname)
    except Exception as e:
        bot.reply_to(message, f"Файл слишком большой или недоступен (лимит ботов ~20 МБ). {e}")
        return
    drop_old_menu(uid)
    old = sessions.get(uid)
    if old and old.get("stems"):
        shutil.rmtree(os.path.join(WORK, f"{uid}_sep"), ignore_errors=True)
    base = os.path.join(WORK, f"{uid}_orig.mp3")
    shutil.move(orig, base)
    g_artist, g_title, _ = guess_from_fname(fname)
    title = title or read_tag(base, "title") or g_title
    artist = artist or read_tag(base, "artist") or g_artist
    # «Исполнитель - Песня / OST …» в названии → разделяем (это точнее, чем канал-загрузчик)
    t_artist, t_title, _ = parse_name(title)
    if t_artist:
        artist, title = t_artist, t_title
    elif t_title:
        title = t_title
    sessions[uid] = {
        "orig": base, "base": base, "fname": fname,
        "title": title, "artist": artist,
        "cover": None, "await": None, "intensity": "средняя", "xf": "средний",
        "applied": [], "dur": probe_dur(base), "menu_msg": None,
    }
    s = sessions[uid]
    msg = bot.send_message(chat, caption(uid), parse_mode="HTML", reply_markup=menu(uid))
    s["menu_msg"] = (chat, msg.message_id)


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
    if ext in AUDIO_EXT:
        handle_incoming_audio(message, d.file_id, d.file_name or "audio.mp3")
    else:
        bot.reply_to(message, "Пришли аудиофайл (mp3, wav, m4a, flac…).")


# ======================= обложка / текст =======================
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
    send_result(message.chat.id, uid, "✓ Обложка")


START_TEXT = (
    "<b>Music Editor</b>\n"
    "Пришли песню — mp3, m4a, wav или голосовое.\n\n"
    "🎚  Slowed · Speed up · 8D · Бас · Reverb · EQ\n"
    "🎤  Минус и акапелла\n"
    "✂️  Обрезка · 🏷 название, исполнитель, обложка\n"
    "🔗  Склейка и мэшап двух треков\n"
    "📜  Текст песни — любой язык\n"
    "📤  Голосовое и кружок\n\n"
    "<i>Или просто напиши «Исполнитель - Название» — пришлю текст песни.</i>"
)


@bot.message_handler(func=lambda m: True, content_types=["text"])
def on_text(message):
    uid = message.from_user.id
    chat = message.chat.id
    txt = (message.text or "").strip()
    if txt.startswith("/start") or txt.startswith("/help"):
        bot.send_message(chat, START_TEXT, parse_mode="HTML")
        return
    if txt.startswith("/"):
        return
    s = sessions.get(uid)
    mode = s.get("await") if s else None
    if mode == "title":
        s["title"] = txt; s["await"] = None
        send_result(chat, uid, "✓ Название")
    elif mode == "artist":
        s["artist"] = txt; s["await"] = None
        send_result(chat, uid, "✓ Исполнитель")
    elif mode == "trim":
        do_trim(message, txt)
    else:
        # любой текст = поиск текста песни
        if s:
            s["await"] = None
        send_lyrics(chat, uid, query=txt)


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
             "-map", "0:a", *MP3, out])
    except Exception as e:
        bot.reply_to(message, f"Не удалось обрезать: {e}")
        return
    _swap_base(s, out); s["await"] = None
    s["applied"].append(f"обрезка {fmt_dur(start)}–{fmt_dur(end)}")
    send_result(message.chat.id, uid)


# ======================= текст песни =======================
LRCLIB = "https://lrclib.net/api/search"
UA = "MusicEditorTelegramBot/1.0"
GENERIC_NAMES = {"voice", "audio", "track", "song", "unknown", "music", "record", "new", "file"}


def guess_from_fname(fname):
    """«Artist - Title (Official Video).mp3» → ('Artist', 'Title', 'Artist - Title')."""
    return parse_name(os.path.splitext(os.path.basename(fname or ""))[0])


def parse_name(n):
    """«Artist - Title / OST … (Official Video)» → ('Artist', 'Title', 'Artist - Title')."""
    n = n or ""
    n = re.sub(r"_+", " ", n)
    n = re.split(r"\s+[/|]\s+", n)[0]
    n = re.sub(r"[\(\[][^\)\]]*(official|video|audio|lyric|клип|премьера|music|mv|hd|4k|remaster)"
               r"[^\)\]]*[\)\]]", "", n, flags=re.I)
    n = re.sub(r"\s+", " ", n).strip(" -–—.")
    if not n or n.lower() in GENERIC_NAMES or re.fullmatch(r"[\d\s\-]+", n):
        return "", "", ""
    parts = re.split(r"\s+[-–—]\s+", n, maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip(), n
    return "", n, n


def http_json(url, params):
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params),
                                 headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def strip_lrc(synced):
    return "\n".join(re.sub(r"^\s*(\[\d+:\d+(?:\.\d+)?\])+\s*", "", ln)
                     for ln in synced.splitlines())


def pick_best(results, dur=None):
    good = []
    for r in results or []:
        text = (r.get("plainLyrics") or "").strip() or strip_lrc(r.get("syncedLyrics") or "").strip()
        if not text or r.get("instrumental"):
            continue
        diff = abs((r.get("duration") or 0) - dur) if dur else 0
        good.append((diff, r, text))
    if not good:
        return None
    good.sort(key=lambda x: x[0])
    diff, r, text = good[0]
    return {"artist": r.get("artistName") or "", "title": r.get("trackName") or "", "text": text}


def lrclib_find(artist="", title="", q="", dur=None):
    tries = []
    if title:
        p = {"track_name": title}
        if artist:
            p["artist_name"] = artist
        tries.append(p)
    qq = q or " ".join(x for x in (artist, title) if x)
    if qq:
        tries.append({"q": qq})
    for p in tries:
        try:
            best = pick_best(http_json(LRCLIB, p), dur)
        except Exception as e:
            log(f"LRCLIB: {e}")
            best = None
        if best:
            return best
    return None


def text_chunks(text, limit=3800):
    out, cur = [], ""
    for line in text.splitlines():
        while len(line) > limit:
            if cur:
                out.append(cur); cur = ""
            out.append(line[:limit]); line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            out.append(cur); cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur)
    return out


def send_long(chat, header, text, markup=None):
    parts = text_chunks(text.strip())
    for i, part in enumerate(parts):
        body = (header + "\n" if i == 0 else "") + \
            "<blockquote expandable>" + esc(part.rstrip()) + "</blockquote>"
        bot.send_message(chat, body, parse_mode="HTML",
                         reply_markup=markup if i == len(parts) - 1 else None)


def lyrics_kb(uid, found):
    row = [("✏️  Другой запрос", "ly:ask")]
    if WHISPER and uid in sessions:
        row.append(("🎙  По голосу", "ly:asr", "primary"))
    return kb([row])


def send_lyrics(chat, uid, query=None):
    s = sessions.get(uid)
    if query:
        artist, title, q = parse_name(query)
        q = query
    elif s:
        artist, title = s.get("artist") or "", s.get("title") or ""
        q = ""
        if not title:
            artist, title, q = guess_from_fname(s.get("fname"))
    else:
        artist = title = q = ""
    if not (title or q):
        no_name(chat, uid)
        return
    dur = s.get("dur") if (s and not query) else None
    bot.send_chat_action(chat, "typing")
    res = lrclib_find(artist, title, q, dur)
    if res:
        head = "📜 <b>" + esc(res["title"]) + "</b>" + \
               (f"\n{esc(res['artist'])}" if res["artist"] else "")
        send_long(chat, head, res["text"], lyrics_kb(uid, True))
        return
    no_name(chat, uid, " ".join(x for x in (artist, title) if x) or q)


def no_name(chat, uid, what=""):
    msg = (f"Не нашёл текст «{esc(what)}» в базе." if what else
           "Не знаю название этой песни.")
    msg += "\nНапиши: <code>Исполнитель - Название</code>"
    if uid in sessions:
        if WHISPER:
            msg += "\nили нажми «По голосу» — нейросеть расшифрует вокал (любой язык)."
        else:
            msg += "\n<i>Для узбекских и редких песен включи распознавание по голосу — install_lyrics.bat</i>"
        sessions[uid]["await"] = "lyrics_q"
    bot.send_message(chat, msg, parse_mode="HTML", reply_markup=lyrics_kb(uid, False))


def transcribe_track(chat, uid):
    s = sessions[uid]
    src = s["orig"]
    if DEMUCS:
        with Busy(chat, "🎙 <b>Шаг 1/2</b> · отделяю голос", "typing", uid):
            try:
                src = separate(uid, s["orig"])["vocals"]   # чистый голос → точнее
            except Exception as e:
                log(f"Demucs для текста не сработал, распознаю по миксу: {e}")
    step = "<b>Шаг 2/2</b> · " if DEMUCS else ""
    with Busy(chat, f"🎙 {step}записываю слова", "typing", uid):
        wav = os.path.join(WORK, f"{uid}_asr.wav")
        run(["-i", src, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav])
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        cmd = WHISPER + [TRANSCRIBE, wav, WHISPER_MODEL, WHISPER_LANG or "auto", WHISPER_BEAM]
        log("Whisper: распознаю текст…")
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        holder = {}
        th = threading.Thread(target=lambda: holder.update(out=p.stdout.read()), daemon=True)
        th.start()
        tail = read_progress(p.stderr, s)
        p.wait(); th.join()
        _rm(wav)
    if p.returncode != 0:
        raise RuntimeError("Whisper не смог: " + tail[-500:])
    out = holder.get("out", b"").decode("utf-8", "replace").strip().splitlines()
    lang = out[0].replace("LANG:", "").strip() if out and out[0].startswith("LANG:") else "?"
    text = "\n".join(out[1:]).strip()
    if not text:
        bot.send_message(chat, "Голос не распознан — возможно, в треке нет вокала.")
        return
    head = (f"🎙 <b>{esc(s.get('title') or 'Текст по голосу')}</b>\n"
            f"<i>распознано нейросетью · язык: {esc(lang)} · возможны ошибки</i>")
    send_long(chat, head, text)


# ======================= склейка / мэшап =======================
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


def do_merge(message, second_path, mode="merge"):
    uid = message.from_user.id
    s = sessions[uid]
    a, b = s["base"], second_path
    info = []
    bfix = b
    ba, bb = detect_bpm(a), detect_bpm(b)
    if ba and bb:
        factor = ba / bb
        if 0.5 <= factor <= 2.0 and abs(factor - 1) > 0.02:
            tmp = tmpname(uid)
            try:
                run(["-i", b, "-filter:a", f"atempo={factor:.4f}",
                     *MP3, tmp])
                bfix = tmp
                info.append(f"темп {bb:.0f}→{ba:.0f}")
            except Exception:
                pass

    out = tmpname(uid)
    try:
        if mode == "mash":
            run(["-i", a, "-i", bfix, "-filter_complex",
                 "[0:a]volume=1[x];[1:a]volume=0.85[y];"
                 "[x][y]amix=inputs=2:duration=longest:normalize=0,dynaudnorm",
                 *MP3, out])
            head = "мэшап"
        else:
            da, db = probe_dur(a), probe_dur(bfix)
            xf = max(1.5, min(XF[s.get("xf", "средний")], da / 2, db / 2))
            run(["-i", a, "-i", bfix, "-filter_complex",
                 f"[0:a][1:a]acrossfade=d={xf:.1f}:c1=tri:c2=tri",
                 *MP3, out])
            head = f"склейка {xf:.0f}с"
    except Exception as e:
        bot.send_message(message.chat.id, f"Не удалось: {e}")
        s["await"] = None
        return
    _swap_base(s, out)
    s["await"] = None
    for f in (b, bfix):
        if f != s["orig"]:
            _rm(f)
    s["applied"].append(head + ("" if not info else f" ({info[0]})"))
    send_result(message.chat.id, uid)


# ======================= экспорт =======================
def export_voice(chat_id, uid):
    s = sessions[uid]
    out = os.path.join(WORK, f"{uid}_voice.ogg")
    run(["-i", s["base"], "-c:a", "libopus", "-b:a", "64k", "-vbr", "on", out])
    with open(out, "rb") as f:
        bot.send_voice(chat_id, f)


def export_note(chat_id, uid):
    s = sessions[uid]
    full = probe_dur(s["base"])
    dur = min(full, 59.5)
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
    if dur < full:
        bot.send_message(chat_id, "Кружок обрезан до 60 сек (ограничение Telegram).")


# ======================= кнопки =======================
@bot.callback_query_handler(func=lambda c: True)
def on_cb(c):
    uid = c.from_user.id
    chat = c.message.chat.id
    act = c.data or ""

    if act == "ly:ask" and uid not in sessions:
        bot.answer_callback_query(c.id)
        bot.send_message(chat, "Напиши: <code>Исполнитель - Название</code>", parse_mode="HTML")
        return
    if uid not in sessions:
        bot.answer_callback_query(c.id, "Сначала пришли песню")
        return
    s = sessions[uid]
    kind, _, arg = act.partition(":")
    if ":" not in act:      # кнопки из старой версии бота
        bot.answer_callback_query(c.id, "Это старое меню — пришли песню заново 🙂")
        try:
            bot.edit_message_reply_markup(chat, c.message.message_id, reply_markup=None)
        except Exception:
            pass
        return

    # мгновенные действия — без лишних сообщений
    if kind == "n":
        bot.answer_callback_query(c.id)
        show_page(c, uid, arg)
        if arg == "vocal":
            prefetch_stems(uid)     # нейросеть начинает работу заранее
        return
    if kind == "o":
        if arg == "int":
            cur = s.get("intensity", "средняя")
            s["intensity"] = INT_ORDER[(INT_ORDER.index(cur) + 1) % len(INT_ORDER)]
            bot.answer_callback_query(c.id, f"Сила: {s['intensity']}")
            show_page(c, uid, "fx")
        else:
            cur = s.get("xf", "средний")
            s["xf"] = XF_ORDER[(XF_ORDER.index(cur) + 1) % len(XF_ORDER)]
            bot.answer_callback_query(c.id, f"Переход: {s['xf']}")
            show_page(c, uid, "merge")
        return
    if act == "fx:vocals" and not DEMUCS:
        bot.answer_callback_query(c.id, "Акапелла работает через нейросеть Demucs — она не "
                                        "установлена (см. VPS_SETUP.md).", show_alert=True)
        return
    if act == "ly:asr" and not WHISPER:
        bot.answer_callback_query(c.id, "Распознавание по голосу не установлено — "
                                        "запусти install_lyrics.bat.", show_alert=True)
        return

    heavy = kind in ("fx", "x") or act == "ly:asr"
    if heavy and s.get("busy"):
        bot.answer_callback_query(c.id, "⏳ Подожди, ещё обрабатываю прошлое действие")
        return
    bot.answer_callback_query(c.id)
    if heavy:
        s["busy"] = True
    try:
        if kind == "fx" and arg in FX_NAMES:
            slow = arg in ("minus", "vocals") and DEMUCS
            text = "🎤 <b>Отделяю голос от музыки</b>" if slow else "⏳ Обрабатываю…"
            with Busy(chat, text, uid=uid if slow else None):
                lbl = do_effect(uid, arg)
            if lbl:
                s["applied"].append(lbl)
                send_result(chat, uid)
        elif kind == "m":
            s["await"] = "merge2" if arg == "merge" else "mash2"
            tip = " Темп подгоню автоматически." if HAVE_LIBROSA else ""
            what = ("приклею его после текущего с плавным переходом" if arg == "merge"
                    else "наложу на текущий — будут звучать одновременно")
            prompt(chat, uid, f"Пришли <b>второй трек</b> — {what}.{tip}", s["await"])
        elif kind == "t":
            if arg == "title":
                prompt(chat, uid, "Пришли новое <b>название</b>:", "title")
            elif arg == "artist":
                prompt(chat, uid, "Пришли нового <b>исполнителя</b>:", "artist")
            else:
                prompt(chat, uid, "Пришли <b>фото</b> — станет обложкой.", "cover")
        elif kind == "x":
            with Busy(chat, "⏳ Готовлю…", "record_voice" if arg == "voice" else "record_video_note"):
                (export_voice if arg == "voice" else export_note)(chat, uid)
        elif act == "do:trim":
            prompt(chat, uid, f"Пришли отрезок: <code>начало конец</code>\n"
                              f"Например: <code>0:15 1:20</code>  ·  длина трека {fmt_dur(probe_dur(s['base']))}",
                   "trim")
        elif act == "do:lyrics":
            send_lyrics(chat, uid)
        elif act == "ly:ask":
            prompt(chat, uid, "Напиши: <code>Исполнитель - Название</code>", "lyrics_q")
        elif act == "ly:asr":
            transcribe_track(chat, uid)
        elif act == "do:cancel":
            s["await"] = None
            try:
                bot.delete_message(chat, c.message.message_id)
            except Exception:
                pass
        elif act == "do:reset":
            _swap_base(s, s["orig"])
            s.update(cover=None, applied=[], **{"await": None})
            send_result(chat, uid, "↺ Вернул оригинал")
        elif act == "do:done":
            mm = s.get("menu_msg")
            if mm and mm[1] == c.message.message_id and c.message.content_type == "audio":
                try:
                    bot.edit_message_reply_markup(chat, c.message.message_id, reply_markup=None)
                except Exception:
                    pass
                s["menu_msg"] = None
                bot.send_message(chat, "✓ Трек готов — сохрани его из сообщения выше.\n"
                                       "Пришли новую песню, когда захочешь.")
            else:
                send_result(chat, uid, "✓ Готово", keyboard=False)
    except Exception as e:
        log(f"Ошибка на кнопке {act}: {e}")
        what = {"ly:asr": "Не получилось распознать голос.",
                "fx:minus": "Не получилось отделить голос.",
                "fx:vocals": "Не получилось отделить голос."}.get(act, "Не получилось обработать.")
        bot.send_message(chat, f"⚠️ {what} Попробуй ещё раз или пришли другой трек.\n"
                               "<i>Подробности — в окне бота на сервере.</i>", parse_mode="HTML")
    finally:
        if heavy:
            s["busy"] = False


def main():
    me = bot.get_me()
    try:
        bot.set_my_commands([types.BotCommand("start", "Как пользоваться")])
    except Exception:
        pass
    print("=" * 56)
    print(f"  Song-бот @{me.username} запущен.")
    print(f"  ffmpeg: {FFMPEG}")
    print(f"  Подбор темпа (librosa):   {'ВКЛ' if HAVE_LIBROSA else 'выкл'}")
    print(f"  Минус/акапелла (Demucs):  {'ВКЛ (' + ' '.join(DEMUCS) + ')' if DEMUCS else 'выкл'}")
    print(f"  Текст по голосу (Whisper): {'ВКЛ (' + ' '.join(WHISPER) + ', ' + WHISPER_MODEL + ')' if WHISPER else 'выкл'}")
    print("  Текст из базы (LRCLIB):   ВКЛ")
    print("  Закрой окно, чтобы остановить.")
    print("=" * 56)
    log("Жду песню…")
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=30)
        except Exception as e:
            log(f"Сбой: {e}. Переподключаюсь через 5 сек…")
            time.sleep(5)


if __name__ == "__main__":
    main()
