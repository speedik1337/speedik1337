# -*- coding: utf-8 -*-
"""
Telegram-бот для редактирования песен (ffmpeg) + ИИ-советчик (Claude).

Эффекты (накладываются друг на друга), эквалайзер, минус (караоке),
склейка и мэшап двух треков, экспорт в голосовое/кружок, ИИ по описанию настроения.

Требования:
  pip install pyTelegramBotAPI         (обязательно)
  pip install librosa                  (необязательно — умный подбор темпа при склейке)
  pip install anthropic                (необязательно — ИИ-советчик; нужен ключ Claude API)
  ffmpeg + ffprobe в PATH              (обязательно)
"""

import os
import re
import sys
import json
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

try:
    import librosa
    import numpy as _np
    HAVE_LIBROSA = True
except Exception:
    HAVE_LIBROSA = False

try:
    from anthropic import Anthropic
    HAVE_ANTHROPIC = True
except Exception:
    HAVE_ANTHROPIC = False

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

AI_KEY = cfg.get("ai", "api_key", fallback="").strip() or os.environ.get("ANTHROPIC_API_KEY", "")
AI_MODEL = cfg.get("ai", "model", fallback="claude-opus-5-5").strip() or "claude-opus-5-5"
if "ВСТАВЬ" in AI_KEY:
    AI_KEY = ""
HAVE_AI = HAVE_ANTHROPIC and bool(AI_KEY)


def find_demucs():
    """Ищем Python, в котором установлена нейросеть Demucs (обычно отдельный Python 3.12)."""
    cands = []
    cfg_py = cfg.get("vocals", "python", fallback="").strip().strip('"')
    if cfg_py:
        cands.append([cfg_py])
    cands += [["py", "-3.12"], [r"C:\Python312\python.exe"], [sys.executable]]
    for c in cands:
        try:
            p = subprocess.run(c + ["-c", "import demucs"], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=120)
            if p.returncode == 0:
                return c
        except Exception:
            pass
    return None


DEMUCS = find_demucs()

bot = telebot.TeleBot(TOKEN, parse_mode=None)
sessions = {}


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


def apply_first_working(uid, variants, extra_out=None):
    """Пробует фильтры по очереди, пока один не сработает (разные версии ffmpeg)."""
    s = sessions[uid]
    last = None
    for af in variants:
        out = tmpname(uid)
        try:
            run(["-i", s["base"], "-map", "0:a", "-af", af, *(extra_out or []),
                 "-c:a", "libmp3lame", "-b:a", "256k", out])
            _swap_base(s, out)
            return
        except Exception as e:
            last = e
            log(f"Фильтр не сработал, пробую другой: {af}\n   причина: {str(e).strip()[-300:]}")
            if os.path.exists(out):
                try:
                    os.remove(out)
                except OSError:
                    pass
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


# ------- один эффект (используется и кнопками, и ИИ) -------
def do_effect(uid, name):
    s = sessions[uid]
    p = cur_int(uid)
    if name == "slowed":
        sr = probe_sr(s["base"]); r = p["rev"]
        apply_first_working(uid, pitch_variants(sr, p["slow"], f"aecho={r[0]}:{r[1]}:{r[2]}:{r[3]}"),
                            ["-ar", str(sr)])
        return "🐌 Slowed"
    if name == "speed":
        sr = probe_sr(s["base"])
        apply_first_working(uid, pitch_variants(sr, p["fast"]), ["-ar", str(sr)])
        return "⚡ Speed up"
    if name == "d8":
        apply_filter(uid, f"apulsator=hz={p['pan']}"); return "🎧 8D"
    if name == "bass":
        apply_filter(uid, f"bass=g={p['bass']}"); return "🔊 Бас"
    if name == "reverb":
        r = p["rev"]; apply_filter(uid, f"aecho={r[0]}:{r[1]}:{r[2]}:{r[3]}"); return "🌊 Reverb"
    if name == "norm":
        apply_filter(uid, "loudnorm=I=-14:TP=-1.5:LRA=11"); return "📈 Громкость"
    if name == "fade":
        dur = probe_dur(s["base"])
        if dur < 5:
            return None
        apply_filter(uid, f"afade=t=in:st=0:d=2,afade=t=out:st={dur-3:.2f}:d=3"); return "🎚 Fade"
    if name == "eq_bass":
        apply_filter(uid, "equalizer=f=80:t=q:w=1:g=6,equalizer=f=250:t=q:w=1:g=3"); return "🎛 EQ Басы+"
    if name == "eq_voice":
        apply_filter(uid, "equalizer=f=2500:t=q:w=1.5:g=5,equalizer=f=150:t=q:w=1:g=-3"); return "🎛 EQ Голос+"
    if name == "eq_treble":
        apply_filter(uid, "treble=g=6,equalizer=f=8000:t=q:w=1:g=4"); return "🎛 EQ Высокие+"
    if name in ("minus", "vocals") and DEMUCS:
        demucs_apply(uid, "no_vocals" if name == "minus" else "vocals")
        return "🎤 Минус (нейросеть)" if name == "minus" else "🗣 Только вокал (нейросеть)"
    if name == "vocals":
        return "NO_DEMUCS"
    if name == "minus":
        apply_first_working(uid, [
            "aformat=channel_layouts=stereo,pan=stereo|c0=0.5*c0-0.5*c1|c1=0.5*c1-0.5*c0",
            "aformat=channel_layouts=stereo,pan=stereo|FL=0.5*FL-0.5*FR|FR=0.5*FR-0.5*FL",
            "aformat=channel_layouts=stereo,stereotools=mlev=0.015625",
            "aformat=channel_layouts=stereo,extrastereo=m=-1",
        ])
        return "🎤 Минус (простой метод — для чистого минуса установи Demucs)"
    return None


# ------- нейросеть Demucs: разделение на голос и музыку -------
def demucs_apply(uid, stem):
    """stem: 'no_vocals' (минус) или 'vocals' (акапелла). Результат кешируется."""
    s = sessions[uid]
    st = s.get("stems")
    # если уже делили этот трек (или текущий трек — результат того разделения), берём из кеша
    if not (st and s["base"] in (st["src"], st.get("out_no_vocals"), st.get("out_vocals"))
            and os.path.exists(st[stem])):
        outdir = os.path.join(WORK, f"{uid}_sep")
        shutil.rmtree(outdir, ignore_errors=True)
        name = f"{uid}_sepin"
        inp = os.path.join(WORK, name + ".wav")
        run(["-i", s["base"], "-ac", "2", "-ar", "44100", inp])
        log("Demucs: отделяю вокал…")
        p = subprocess.run(DEMUCS + ["-m", "demucs", "--two-stems=vocals", "-n", "htdemucs",
                                     "-o", outdir, inp],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if os.path.exists(inp):
            os.remove(inp)
        folder = os.path.join(outdir, "htdemucs", name)
        if p.returncode != 0 or not os.path.exists(os.path.join(folder, "no_vocals.wav")):
            err = p.stderr.decode("utf-8", "replace")[-600:]
            raise RuntimeError("Demucs не смог обработать трек: " + err)
        st = {"src": s["base"],
              "no_vocals": os.path.join(folder, "no_vocals.wav"),
              "vocals": os.path.join(folder, "vocals.wav")}
        s["stems"] = st
    out = tmpname(uid)
    run(["-i", st[stem], "-c:a", "libmp3lame", "-b:a", "256k", out])
    keep_src = st["src"]
    old = s["base"]
    s["base"] = out
    # не удаляем исходник разделения, чтобы можно было взять вторую дорожку
    if old not in (keep_src, s.get("orig"), out) and os.path.exists(old):
        try:
            os.remove(old)
        except OSError:
            pass
    st["out_" + stem] = out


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
    kw = dict(caption=note or "Готово", title=s.get("title") or None,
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
    s = sessions.get(uid, {}) if uid else {}
    inten = s.get("intensity", "средняя")
    xf = s.get("xf", "средний")
    m = types.InlineKeyboardMarkup(row_width=2)
    B = types.InlineKeyboardButton
    m.add(B("🐌 Slowed", callback_data="slowed"), B("⚡ Speed up", callback_data="speed"))
    m.add(B("🎧 8D", callback_data="d8"), B("🔊 Бас", callback_data="bass"))
    m.add(B("🌊 Reverb", callback_data="reverb"), B("📈 Громкость", callback_data="norm"))
    m.add(B("🎚 Fade", callback_data="fade"), B("🎛 Эквалайзер", callback_data="eq"))
    m.add(B("🎤 Минус (без голоса)", callback_data="minus"), B("🗣 Только вокал", callback_data="vocals"))
    m.add(B("✂️ Обрезать", callback_data="trim"))
    m.add(B("🖼 Обложка", callback_data="cover"), B("📝 Название", callback_data="title"))
    m.add(B("🎤 Исполнитель", callback_data="artist"), B("🔗 Склеить", callback_data="merge"))
    m.add(B("🎚 Мэшап", callback_data="mash"), B(f"↔️ Переход: {xf}", callback_data="xf"))
    m.add(B(f"⚙️ Сила: {inten}", callback_data="intensity"), B("♻️ Сброс", callback_data="reset"))
    m.add(B("🎙 В голосовое", callback_data="voice"), B("⭕ Кружок", callback_data="note"))
    m.add(B("🤖 ИИ-настроение", callback_data="ai"), B("✅ Прислать", callback_data="send"))
    return m


def eq_menu():
    m = types.InlineKeyboardMarkup(row_width=2)
    B = types.InlineKeyboardButton
    m.add(B("Басы +", callback_data="eq_bass"), B("Голос +", callback_data="eq_voice"))
    m.add(B("Высокие +", callback_data="eq_treble"), B("↩️ Назад", callback_data="back"))
    return m


# ------- приём аудио -------
def download_as_mp3(uid, file_id, fname):
    info = bot.get_file(file_id)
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
    pending = sessions.get(uid, {}).get("await")
    if uid in sessions and pending in ("merge2", "mash2"):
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
    base = os.path.join(WORK, f"{uid}_orig.mp3")
    shutil.move(orig, base)
    sessions[uid] = {
        "orig": base, "base": base,
        "title": title or read_tag(base, "title"),
        "artist": artist or read_tag(base, "artist"),
        "cover": None, "await": None, "intensity": "средняя", "xf": "средний",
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
        bits = ["slowed, speed up, 8D, бас, reverb, громкость, fade, эквалайзер, минус (караоке)",
                "обрезка, обложка, название, исполнитель, склейка, мэшап, голосовое, кружок"]
        extra = []
        extra.append("✅ минус и акапелла через нейросеть" if DEMUCS
                     else "ℹ️ чистый минус: установи Demucs (VPS_SETUP.md)")
        extra.append("✅ умный подбор темпа при склейке" if HAVE_LIBROSA
                     else "ℹ️ подбор темпа: установи librosa (install_ai.bat)")
        extra.append("✅ ИИ-советчик включён" if HAVE_AI
                     else "ℹ️ ИИ-советчик: нужен ключ Claude (см. README)")
        bot.reply_to(message, "Пришли песню (аудио) — дам кнопки:\n• " + "\n• ".join(bits) +
                     "\n" + "\n".join(extra))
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
    elif mode == "ai":
        s["await"] = None
        ai_handle(message, txt)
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


# ------- склейка / мэшап -------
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
                     "-c:a", "libmp3lame", "-b:a", "256k", tmp])
                bfix = tmp
                info.append(f"темп {bb:.0f}→{ba:.0f}")
            except Exception:
                info.append(f"BPM {ba:.0f}/{bb:.0f}")
        else:
            info.append(f"BPM {ba:.0f}/{bb:.0f}")
    elif not HAVE_LIBROSA:
        info.append("без бит-мэтчинга")

    out = tmpname(uid)
    try:
        if mode == "mash":
            run(["-i", a, "-i", bfix, "-filter_complex",
                 "[0:a]volume=1[x];[1:a]volume=0.85[y];"
                 "[x][y]amix=inputs=2:duration=longest:normalize=0,dynaudnorm",
                 "-c:a", "libmp3lame", "-b:a", "256k", out])
            head = "🎚 Мэшап внахлёст"
        else:
            da, db = probe_dur(a), probe_dur(bfix)
            xf = max(1.5, min(XF[s.get("xf", "средний")], da / 2, db / 2))
            run(["-i", a, "-i", bfix, "-filter_complex",
                 f"[0:a][1:a]acrossfade=d={xf:.1f}:c1=tri:c2=tri",
                 "-c:a", "libmp3lame", "-b:a", "256k", out])
            head = f"🔗 Склеено (переход {xf:.0f}с)"
    except Exception as e:
        bot.send_message(message.chat.id, f"Не удалось: {e}")
        s["await"] = None
        return
    _swap_base(s, out)
    s["await"] = None
    if b != s["orig"] and os.path.exists(b):
        try:
            os.remove(b)
        except OSError:
            pass
    tail = (" · " + " · ".join(info)) if info else ""
    send_result(message.chat.id, uid, head + tail)


# ------- экспорт -------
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


# ------- ИИ-советчик -------
AI_VOCAB = ["slowed", "speed", "d8", "bass", "reverb", "norm", "fade",
            "eq_bass", "eq_voice", "eq_treble", "minus", "vocals"]


def ai_plan(desc):
    client = Anthropic(api_key=AI_KEY)
    system = (
        "Ты подбираешь аудиоэффекты для песни по описанию настроения от пользователя. "
        "Используй ТОЛЬКО эти эффекты (их коды): "
        "slowed (медленно+реверб), speed (быстрее/nightcore), d8 (8D-объём), bass (бас+), "
        "reverb (эхо/объём), norm (ровная громкость), fade (плавный вход/выход), "
        "eq_bass, eq_voice, eq_treble (эквалайзер), minus (убрать вокал/караоке), vocals (оставить только голос). "
        "Верни СТРОГО JSON без пояснений в формате: "
        "{\"mood\":\"<2-4 слова по-русски>\",\"intensity\":\"слабая|средняя|сильная\","
        "\"steps\":[\"<код>\", ...]}. 1–4 эффекта, по порядку применения."
    )
    msg = client.messages.create(
        model=AI_MODEL, max_tokens=400, system=system,
        messages=[{"role": "user", "content": desc}],
    )
    txt = "".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text")
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        raise ValueError("ИИ не вернул план")
    data = json.loads(m.group(0))
    steps = [s for s in data.get("steps", []) if s in AI_VOCAB][:4]
    if not steps:
        raise ValueError("ИИ не выбрал подходящих эффектов")
    data["steps"] = steps
    return data


def ai_handle(message, desc):
    uid = message.from_user.id
    s = sessions[uid]
    if not HAVE_AI:
        bot.reply_to(message, "ИИ-советчик не настроен. Нужен ключ Claude API в config.ini "
                              "(секция [ai]) и  pip install anthropic. Подробности в README.")
        return
    bot.send_chat_action(message.chat.id, "typing")
    try:
        plan = ai_plan(desc)
    except Exception as e:
        bot.reply_to(message, f"ИИ не смог подобрать: {e}")
        return
    if plan.get("intensity") in INT:
        s["intensity"] = plan["intensity"]
    labels = []
    for st in plan["steps"]:
        try:
            lbl = do_effect(uid, st)
            if lbl:
                labels.append(lbl)
        except Exception:
            pass
    mood = plan.get("mood", "готово")
    send_result(message.chat.id, uid, f"🤖 {mood}: " + (", ".join(labels) if labels else "—"))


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
        if act in ("slowed", "speed", "d8", "bass", "reverb", "norm", "fade",
                   "eq_bass", "eq_voice", "eq_treble", "minus", "vocals"):
            if act in ("minus", "vocals") and DEMUCS:
                bot.send_message(chat, "⏳ Нейросеть отделяет голос от музыки, это 1–4 минуты…")
                bot.send_chat_action(chat, "upload_audio")
            lbl = do_effect(uid, act)
            if lbl == "NO_DEMUCS":
                bot.send_message(chat, "«Только вокал» работает через нейросеть Demucs. "
                                       "Она не установлена — см. VPS_SETUP.md, раздел про Demucs.")
            elif lbl is None:
                bot.send_message(chat, "Трек слишком короткий для этого эффекта.")
            else:
                send_result(chat, uid, lbl)
        elif act == "eq":
            bot.send_message(chat, "Выбери эквалайзер:", reply_markup=eq_menu())
        elif act == "back":
            bot.send_message(chat, "Меню:", reply_markup=menu(uid))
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
            tip = "Бот подберёт темп и плавно склеит." if HAVE_LIBROSA else "Будет плавный кроссфейд."
            bot.send_message(chat, "Пришли ВТОРОЙ трек — приклею его к текущему.\n" + tip)
        elif act == "mash":
            s["await"] = "mash2"
            tip = "Бот подгонит темп и наложит треки друг на друга." if HAVE_LIBROSA \
                else "Наложу треки друг на друга."
            bot.send_message(chat, "Пришли ВТОРОЙ трек для мэшапа (звучат одновременно).\n" + tip)
        elif act == "xf":
            cur = s.get("xf", "средний")
            s["xf"] = XF_ORDER[(XF_ORDER.index(cur) + 1) % len(XF_ORDER)]
            _refresh(chat, c, uid)
        elif act == "intensity":
            cur = s.get("intensity", "средняя")
            s["intensity"] = INT_ORDER[(INT_ORDER.index(cur) + 1) % len(INT_ORDER)]
            _refresh(chat, c, uid)
        elif act == "ai":
            if not HAVE_AI:
                bot.send_message(chat, "ИИ-советчик не настроен (нужен ключ Claude API в config.ini "
                                       "[ai] и pip install anthropic). См. README.")
            else:
                s["await"] = "ai"
                bot.send_message(chat, "Опиши настроение словами — подберу эффекты.\n"
                                       "Напр.: «сделай грустно и медленно», «энергично для спортзала», "
                                       "«убери голос, нужен минус».")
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
        log(f"Ошибка на кнопке {act}: {e}")
        bot.send_message(chat, f"Ошибка: {str(e)[-700:]}")


def _refresh(chat, c, uid):
    try:
        bot.edit_message_reply_markup(chat, c.message.message_id, reply_markup=menu(uid))
    except Exception:
        bot.send_message(chat, "Обновлено.", reply_markup=menu(uid))


def main():
    me = bot.get_me()
    print("=" * 54)
    print(f"  Song-бот @{me.username} запущен.")
    print(f"  ffmpeg: {FFMPEG}")
    print(f"  Бит-мэтчинг (librosa): {'ВКЛ' if HAVE_LIBROSA else 'выкл'}")
    print(f"  Нейросеть-минус (Demucs): {'ВКЛ (' + ' '.join(DEMUCS) + ')' if DEMUCS else 'выкл'}")
    print(f"  ИИ-советчик (Claude {AI_MODEL}): {'ВКЛ' if HAVE_AI else 'выкл'}")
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
