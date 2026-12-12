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
from contextlib import contextmanager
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

cfg = configparser.ConfigParser(strict=False)
if os.path.exists(CONFIG_PATH):
    for _enc in ("utf-8-sig", "cp1251"):       # Блокнот может сохранить с BOM или в ANSI
        try:
            cfg = configparser.ConfigParser(strict=False)
            cfg.read(CONFIG_PATH, encoding=_enc)
            break
        except UnicodeDecodeError:
            continue
        except configparser.Error as _e:
            die(f"Ошибка в config.ini: {_e}")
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


def _ids(v):
    return {int(x) for x in re.findall(r"\d+", v or "")}


def _int(sec, key, default):
    """Число из config.ini; если там опечатка — берём значение по умолчанию."""
    try:
        return int(cfg.get(sec, key, fallback=str(default)).strip() or default)
    except ValueError:
        print(f"[config.ini] [{sec}] {key}: не число — беру {default}")
        return default


ADMINS = _ids(cfg.get("admin", "ids", fallback=""))
LIMIT_TRACKS = max(0, _int("limits", "tracks_per_day", 30))
LIMIT_HEAVY = max(0, _int("limits", "neural_per_day", 10))
PARALLEL = min(8, max(1, _int("limits", "parallel", 2)))
WEBAPP_URL = cfg.get("webapp", "url", fallback="").strip()
STATS_PATH = os.path.join(HERE, "stats.json")

DEMUCS = find_python_with("demucs", ("vocals", "python"))
WHISPER = find_python_with("faster_whisper", ("lyrics", "python"), ("vocals", "python"))

bot = telebot.TeleBot(TOKEN, parse_mode=None, num_threads=16)
sessions = {}
esc = html.escape


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}")


INT = {
    # rev — реверберация из коротких отражений (объём зала без отдельных повторов эха)
    "слабая":  {"slow": 0.92, "fast": 1.12, "bass": 5, "pan": 0.05,
                "rev": (1.0, 0.85, "40|65|95", "0.25|0.18|0.12")},
    "средняя": {"slow": 0.85, "fast": 1.22, "bass": 8, "pan": 0.08,
                "rev": (1.0, 0.8, "35|60|90|130|180", "0.32|0.26|0.2|0.15|0.1")},
    "сильная": {"slow": 0.78, "fast": 1.35, "bass": 12, "pan": 0.12,
                "rev": (1.0, 0.75, "30|55|85|120|165|220", "0.38|0.32|0.26|0.2|0.15|0.1")},
}
INT_ORDER = ["слабая", "средняя", "сильная"]
XF = {"короткий": 3.0, "средний": 6.0, "длинный": 10.0}
XF_ORDER = ["короткий", "средний", "длинный"]
# быстрый, но качественный mp3
MP3 = ["-c:a", "libmp3lame", "-b:a", "256k", "-compression_level", "7"]
locks = {}


def ulock(uid):
    return locks.setdefault(uid, threading.Lock())


# ======================= очередь (защита от перегрузки) =======================
class Gate:
    """Очередь «по порядку»: одновременно работают не больше slots задач."""
    def __init__(self, slots, name):
        self.slots, self.name = slots, name
        self.active, self.q = 0, []
        self.cv = threading.Condition()

    def free(self):
        with self.cv:
            return self.active < self.slots and not self.q

    def waiting(self):
        with self.cv:
            return len(self.q)

    def try_acquire(self):
        with self.cv:
            if self.active < self.slots and not self.q:
                self.active += 1
                return True
            return False

    def acquire(self, on_wait=None):
        tok, last = object(), None
        with self.cv:
            self.q.append(tok)
        try:
            while True:
                with self.cv:
                    if self.q[0] is tok and self.active < self.slots:
                        self.q.pop(0)
                        self.active += 1
                        self.cv.notify_all()
                        return
                    pos = self.q.index(tok) + 1
                    if pos == last:
                        self.cv.wait(3)
                        continue
                last = pos
                if on_wait:
                    try:
                        on_wait(pos)
                    except Exception:
                        pass
        except BaseException:
            with self.cv:
                if tok in self.q:
                    self.q.remove(tok)
                self.cv.notify_all()
            raise

    def release(self):
        with self.cv:
            self.active -= 1
            self.cv.notify_all()


HEAVY = Gate(1, "нейросеть")        # Demucs / Whisper — по одной (2 ядра)
LIGHT = Gate(PARALLEL, "эффекты")    # обычные эффекты ffmpeg


@contextmanager
def queue_wait(chat, gate, skip=False):
    """Ждём своей очереди; если ждать — показываем «ты N-й в очереди»."""
    if skip:
        yield
        return
    msg = [None]

    def on_wait(pos):
        text = (f"⏳ <b>Очередь</b> · ты {pos}-й\n"
                f"<i>Бот сейчас занят, начну автоматически</i>")
        if msg[0] is None:
            msg[0] = bot.send_message(chat, text, parse_mode="HTML")
        else:
            bot.edit_message_text(text, chat, msg[0].message_id, parse_mode="HTML")

    gate.acquire(on_wait)
    if msg[0] is not None:
        try:
            bot.delete_message(chat, msg[0].message_id)
        except Exception:
            pass
    try:
        yield
    finally:
        gate.release()


# ======================= отмена шага =======================
HIST_MAX = 10


def snapshot(s):
    return {"base": s["base"], "applied": list(s.get("applied") or []),
            "title": s.get("title"), "artist": s.get("artist"), "cover": s.get("cover")}


def _referenced(s):
    st = s.get("stems") or {}
    return {s.get("orig"), s.get("base"), st.get("src")} | {h["base"] for h in s.get("hist", [])}


def remember(uid, snap):
    """Запоминаем состояние ДО успешного изменения — для «Отменить»."""
    s = sessions[uid]
    h = s.setdefault("hist", [])
    h.append(snap)
    while len(h) > HIST_MAX:
        old = h.pop(0)
        if old["base"] not in _referenced(s):
            _rm(old["base"])


def restore(s, snap):
    s.update(base=snap["base"], applied=list(snap["applied"]), title=snap["title"],
             artist=snap["artist"], cover=snap["cover"])


def undo(uid):
    s = sessions[uid]
    h = s.get("hist") or []
    if not h:
        return False
    cur = s["base"]
    restore(s, h.pop())
    if cur not in _referenced(s):
        _rm(cur)
    return True


# ======================= ffmpeg =======================
def run(args):
    p = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *args],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0 and "-compression_level" in args:
        # на некоторых сборках ffmpeg эта настройка mp3 не поддерживается — пробуем без неё
        i = args.index("-compression_level")
        if MP3[-2:] == ["-compression_level", "7"]:
            del MP3[-2:]
            log("ffmpeg: отключаю -compression_level (не поддерживается этой версией)")
        return run(args[:i] + args[i + 2:])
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
    """Новый текущий трек. Старый файл не удаляем — он нужен для «Отменить»
    (лишние чистятся в remember/undo и при новой песне)."""
    s["base"] = out


def apply_filter(uid, af):
    s = sessions[uid]
    out = tmpname(uid)
    run(["-i", s["base"], "-map", "0:a:0", "-af", af, *MP3, out])
    _swap_base(s, out)


def apply_first_working(uid, variants, extra_out=None):
    """Пробует фильтры по очереди, пока один не сработает (разные версии ffmpeg)."""
    s = sessions[uid]
    last = None
    for af in variants:
        out = tmpname(uid)
        try:
            run(["-i", s["base"], "-map", "0:a:0", "-af", af, *(extra_out or []),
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


LAME_SR = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)


def out_sr(sr):
    """Частота для mp3 (96 кГц и т.п. mp3 не умеет — берём 48/44.1 кГц)."""
    return sr if sr in LAME_SR else (48000 if sr > 48000 else 44100)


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
                            ["-ar", str(out_sr(sr))])
        return "Slowed"
    if name == "speed":
        sr = probe_sr(s["base"])
        apply_first_working(uid, pitch_variants(sr, p["fast"]), ["-ar", str(out_sr(sr))])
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

    if not HEAVY.try_acquire():      # нейросеть занята другими — не мешаем очереди
        return
    s["prefetching"] = True

    def job():
        try:
            separate(uid, src)
        except Exception as e:
            log(f"Предзагрузка Demucs не удалась: {e}")
        finally:
            s["prefetching"] = False
            HEAVY.release()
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
    s["base"] = out
    st["out_" + stem] = out


# ======================= отправка результата =======================
def render(uid):
    """Готовый mp3: звук + обложка + теги. Своё имя файла на каждый вызов —
    два действия подряд не перепишут файл друг другу."""
    s = sessions[uid]
    out = os.path.join(WORK, f"{uid}_final{int(time.time() * 1000)}.mp3")
    tags = ["-id3v2_version", "3"]
    if s.get("title"):
        tags += ["-metadata", f"title={s['title']}"]
    if s.get("artist"):
        tags += ["-metadata", f"artist={s['artist']}"]
    cover = s.get("cover") if s.get("cover") and os.path.exists(s["cover"]) else None
    copy_ok = s["base"].lower().endswith(".mp3")
    # от лучшего варианта к самому простому: что-нибудь да сработает
    plans = []
    for with_cover in ([True, False] if cover else [False]):
        for copy in ([True, False] if copy_ok else [False]):
            plans.append((with_cover, copy))
    last = None
    for with_cover, copy in plans:
        args = ["-i", s["base"]]
        maps = ["-map", "0:a:0"]
        if with_cover:
            args += ["-i", cover]
            maps += ["-map", "1:v:0", "-c:v", "mjpeg",
                     "-metadata:s:v", "title=Album cover", "-disposition:v", "attached_pic"]
        audio = ["-c:a", "copy"] if copy else MP3
        try:
            run(args + maps + audio + tags + [out])
            if probe_dur(out) > 0:
                return out
        except Exception as e:
            last = e
            log(f"Сборка mp3 не удалась (обложка={with_cover}, копия={copy}): {str(e).strip()[-200:]}")
        _rm(out)
    raise RuntimeError(f"не смог собрать mp3: {last}")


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
    a = s.get("artist") or "Неизвестный исполнитель"
    return f"🎧  <b>{esc(t)}</b>\n👤  {esc(a)}"


def caption(uid, note=""):
    s = sessions[uid]
    applied = s.get("applied") or []
    chain = " → ".join(applied[-5:]) if applied else "оригинал"
    lines = [track_line(uid),
             f"<blockquote>⏱  {fmt_dur(probe_dur(s['base']))}     🎚  {esc(chain)}</blockquote>"]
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


def send_menu_text(chat_id, uid, text):
    """Запасной вариант: текст + меню, чтобы кнопки никогда не пропадали."""
    drop_old_menu(uid)
    try:
        m = bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=menu(uid))
        sessions[uid]["menu_msg"] = (chat_id, m.message_id)
    except Exception as e:
        log(f"Не смог отправить меню: {e}")


def send_result(chat_id, uid, note="", keyboard=True):
    try:
        out = render(uid)
    except Exception as e:
        log(f"Ошибка сборки трека: {e}")
        send_menu_text(chat_id, uid, "⚠️ Не получилось собрать трек. Попробуй ещё раз "
                                     "или «↶ Отменить» последний шаг.")
        return
    try:
        _send_result(chat_id, uid, out, note, keyboard)
    finally:
        _rm(out)


def _send_result(chat_id, uid, out, note, keyboard):
    s = sessions[uid]
    size_mb = os.path.getsize(out) / 1048576
    if size_mb > 49:
        send_menu_text(chat_id, uid, f"⚠️ Трек получился {size_mb:.0f} МБ — Telegram не даёт ботам "
                                     "отправлять файлы больше 50 МБ.\nОбрежь его (✂️) или «↶ Отменить».")
        return
    drop_old_menu(uid)
    th = thumb_for(uid)
    kw = dict(caption=caption(uid, note), parse_mode="HTML",
              title=s.get("title") or None, performer=s.get("artist") or None,
              reply_markup=menu(uid) if keyboard else None)
    msg = None
    # 1) красиво: обложка + подпись;  2) попроще;  3) файлом — чтобы трек дошёл в любом случае
    attempts = [dict(kw, thumb=th), dict(kw, thumb=None),
                dict(kw, thumb=None, caption=re.sub(r"<[^>]+>", "", kw["caption"]), parse_mode=None)]
    last = None
    for a in attempts:
        thp = a.pop("thumb")
        try:
            with open(out, "rb") as f:
                if thp:
                    with open(thp, "rb") as tf:
                        try:
                            msg = bot.send_audio(chat_id, f, thumbnail=tf, timeout=120, **a)
                        except TypeError:
                            f.seek(0)
                            msg = bot.send_audio(chat_id, f, timeout=120, **a)
                else:
                    msg = bot.send_audio(chat_id, f, timeout=120, **a)
            break
        except Exception as e:
            last = e
            log(f"Telegram не принял трек ({e}), пробую по-другому…")
    if msg is None:
        try:
            with open(out, "rb") as f:
                msg = bot.send_document(chat_id, f, caption=re.sub(r"<[^>]+>", "", kw["caption"])[:1000],
                                        reply_markup=kw["reply_markup"], timeout=120,
                                        visible_file_name=(s.get("title") or "track") + ".mp3")
        except Exception as e:
            log(f"Не смог отправить трек: {last} / {e}")
            if keyboard:
                send_menu_text(chat_id, uid, "⚠️ Telegram не принял трек. Попробуй ещё раз через минуту.")
            return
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


@contextmanager
def busy(uid):
    """Флаг «занят»: пока трек обрабатывается, другие действия просят подождать."""
    s = sessions.get(uid) or {}
    s["busy"] = True
    try:
        yield
    finally:
        s["busy"] = False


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


BACK = ("←  Назад в меню", "n:main")


def menu(uid=None, page="main"):
    s = sessions.get(uid, {}) if uid else {}
    if page == "fx":
        return kb([
            [("🐌 Slowed", "fx:slowed"), ("⚡ Speed up", "fx:speed"), ("🎧 8D", "fx:d8")],
            [("🔊 Бас", "fx:bass"), ("🌊 Reverb", "fx:reverb"), ("📈 Громче", "fx:norm")],
            [("EQ басы", "fx:eq_bass"), ("EQ голос", "fx:eq_voice"), ("EQ высокие", "fx:eq_treble")],
            [(f"⚙️  Сила: {s.get('intensity', 'средняя')}", "o:int", "primary")],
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
            [("✨  Умная склейка", "m:merge", "primary")],
            [("🎚  Мэшап — одновременно", "m:mash")],
            [(f"↔️  Переход: {s.get('xf', 'средний')}", "o:xf")],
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
        [("🎚  Эффекты", "n:fx", "primary"), ("🎹  Вокал", "n:vocal", "primary")],
        [("✂️  Обрезать", "do:trim"), ("📜  Текст", "do:lyrics")],
        [("🔗  Склейка", "n:merge"), ("🏷  Теги", "n:tags")],
        [("📤  Экспорт", "n:export"), ("↶  Отменить", "do:undo")],
        [("↺  Сброс", "do:reset", "danger"), ("✅  Готово", "do:done", "success")],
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


# ======================= статистика / лимиты =======================
_stats_lock = threading.Lock()


def _load_stats():
    try:
        with open(STATS_PATH, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    d.setdefault("users", {}); d.setdefault("days", {}); d.setdefault("fx", {})
    d.setdefault("totals", {"tracks": 0, "actions": 0})
    return d


STATS = _load_stats()


def _save_stats():
    tmp = STATS_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(STATS, f, ensure_ascii=False)
        os.replace(tmp, STATS_PATH)
    except Exception as e:
        log(f"Не смог сохранить статистику: {e}")


def today():
    return datetime.now().strftime("%Y-%m-%d")


def _day():
    days = STATS["days"]
    if today() not in days:
        for old in sorted(days)[:-120]:         # храним ~4 месяца по дням
            days.pop(old, None)
    d = days.setdefault(today(), {"tracks": 0, "actions": 0, "users": [], "new": 0})
    for k, v in (("tracks", 0), ("actions", 0), ("new", 0)):
        d.setdefault(k, v)
    d.setdefault("users", [])
    return d


def touch(user):
    """Запоминаем пользователя (для статистики и рассылки)."""
    if not user:
        return
    with _stats_lock:
        k = str(user.id)
        u = STATS["users"].get(k)
        name = " ".join(x for x in (user.first_name, user.last_name) if x)
        changed = u is None
        if u is None:
            u = STATS["users"][k] = {"first": today(), "tracks": 0, "actions": 0}
            _day()["new"] += 1
        new = dict(name=name, username=user.username or "", last=today())
        if any(u.get(a) != b for a, b in new.items()):
            u.update(new); changed = True
        d = _day()
        if user.id not in d["users"]:
            d["users"].append(user.id); changed = True
        if changed:                      # не пишем файл на каждое сообщение
            _save_stats()


def count(uid, kind, fx=None):
    """kind: tracks / actions / heavy"""
    with _stats_lock:
        u = STATS["users"].setdefault(str(uid), {"first": today(), "tracks": 0, "actions": 0})
        if u.get("day") != today():
            u["day"], u["d_tracks"], u["d_heavy"] = today(), 0, 0
        d = _day()
        if kind == "tracks":
            u["tracks"] = u.get("tracks", 0) + 1; u["d_tracks"] = u.get("d_tracks", 0) + 1
            d["tracks"] = d.get("tracks", 0) + 1; STATS["totals"]["tracks"] += 1
        elif kind == "heavy":
            u["d_heavy"] = u.get("d_heavy", 0) + 1
        else:
            u["actions"] = u.get("actions", 0) + 1
            d["actions"] = d.get("actions", 0) + 1; STATS["totals"]["actions"] += 1
            if fx:
                STATS["fx"][fx] = STATS["fx"].get(fx, 0) + 1
        _save_stats()


def limit_ok(uid, kind, chat):
    """Проверка дневного лимита (админов не ограничиваем)."""
    if uid in ADMINS:
        return True
    lim = LIMIT_TRACKS if kind == "tracks" else LIMIT_HEAVY
    if lim <= 0:
        return True
    u = STATS["users"].get(str(uid)) or {}
    used = u.get("d_tracks" if kind == "tracks" else "d_heavy", 0) if u.get("day") == today() else 0
    if used >= lim:
        what = "песен" if kind == "tracks" else "обработок нейросетью"
        bot.send_message(chat, f"🌙 На сегодня лимит: {lim} {what} в день.\nПриходи завтра 🙂")
        return False
    if kind == "heavy":
        count(uid, "heavy")
    return True


# ======================= админ-панель =======================
admin_state = {}     # uid админа -> {"await": "broadcast"} / {"msg": (chat, id)}


def is_admin(uid):
    return uid in ADMINS


def admin_text():
    d = STATS["days"].get(today(), {})
    users = STATS["users"]
    top = sorted(STATS["fx"].items(), key=lambda x: -x[1])[:5]
    top_s = " · ".join(f"{k} {v}" for k, v in top) or "—"
    week = sum(len(STATS["days"].get(k, {}).get("users", []))
               for k in sorted(STATS["days"])[-7:])
    lim = (f"{LIMIT_TRACKS or '∞'} песен · {LIMIT_HEAVY or '∞'} нейросеть в день")
    return (
        "📊 <b>Статистика бота</b>\n\n"
        f"👥 Пользователей: <b>{len(users)}</b>\n"
        f"      сегодня: {len(d.get('users', []))} · новых: {d.get('new', 0)}\n"
        f"🎵 Песен: <b>{STATS['totals']['tracks']}</b> · сегодня {d.get('tracks', 0)}\n"
        f"⚙️ Обработок: <b>{STATS['totals']['actions']}</b> · сегодня {d.get('actions', 0)}\n"
        f"📅 Активность за 7 дней: {week} посещений\n\n"
        f"🔥 Популярное: {esc(top_s)}\n\n"
        f"⏳ Нейросеть: {'занята' if not HEAVY.free() else 'свободна'}"
        f" · в очереди {HEAVY.waiting() + LIGHT.waiting()}\n"
        f"📏 Лимиты: {lim}\n"
        f"<i>обновлено {datetime.now():%H:%M:%S}</i>"
    )


def admin_kb():
    return kb([[("🔄  Обновить", "a:refresh"), ("👥  Последние", "a:users")],
               [("📢  Рассылка всем", "a:bc", "primary")]])


@bot.message_handler(commands=["myid"])
def cmd_myid(message):
    touch(message.from_user)
    bot.reply_to(message, f"Твой ID: <code>{message.from_user.id}</code>\n"
                          "<i>Впиши его в config.ini → [admin] ids, чтобы открыть /admin</i>",
                 parse_mode="HTML")


@bot.message_handler(commands=["admin", "stats"])
def cmd_admin(message):
    uid = message.from_user.id
    if not is_admin(uid):
        return
    bot.send_message(message.chat.id, admin_text(), parse_mode="HTML", reply_markup=admin_kb())


def admin_cb(c, arg):
    uid, chat = c.from_user.id, c.message.chat.id
    if arg == "refresh":
        bot.answer_callback_query(c.id, "Обновлено")
        try:
            bot.edit_message_text(admin_text(), chat, c.message.message_id,
                                  parse_mode="HTML", reply_markup=admin_kb())
        except Exception:
            pass
    elif arg == "users":
        bot.answer_callback_query(c.id)
        last = sorted(STATS["users"].items(), key=lambda x: x[1].get("last", ""), reverse=True)[:20]
        lines = []
        for k, u in last:
            nick = f"@{u['username']}" if u.get("username") else esc(u.get("name") or k)
            lines.append(f"• {nick} — {u.get('tracks', 0)} песен, был {u.get('last', '?')}")
        bot.send_message(chat, "👥 <b>Последние 20</b>\n\n" + ("\n".join(lines) or "пока никого"),
                         parse_mode="HTML")
    elif arg == "bc":
        bot.answer_callback_query(c.id)
        admin_state[uid] = {"await": "broadcast"}
        bot.send_message(chat, "📢 Пришли сообщение для рассылки — текст, фото, видео, аудио.\n"
                               "Его получат все пользователи бота (как есть).",
                         reply_markup=kb([[("Отмена", "a:cancel", "danger")]]))
    elif arg == "cancel":
        bot.answer_callback_query(c.id, "Отменено")
        admin_state.pop(uid, None)
        try:
            bot.delete_message(chat, c.message.message_id)
        except Exception:
            pass
    elif arg == "send":
        st = admin_state.pop(uid, None)
        if not st or "msg" not in st:
            bot.answer_callback_query(c.id, "Нечего отправлять")
            return
        bot.answer_callback_query(c.id, "Рассылка началась")
        try:
            bot.edit_message_reply_markup(chat, c.message.message_id, reply_markup=None)
        except Exception:
            pass
        threading.Thread(target=broadcast, args=(chat, *st["msg"]), daemon=True).start()


def broadcast(admin_chat, src_chat, src_id):
    ids = [int(k) for k in STATS["users"]]
    ok = fail = 0
    status = bot.send_message(admin_chat, f"📢 Отправляю… 0 / {len(ids)}")
    for i, u in enumerate(ids, 1):
        try:
            bot.copy_message(u, src_chat, src_id)
            ok += 1
        except Exception:
            fail += 1
        time.sleep(0.05)             # лимит Telegram ~30 сообщений/сек
        if i % 25 == 0:
            try:
                bot.edit_message_text(f"📢 Отправляю… {i} / {len(ids)}", admin_chat, status.message_id)
            except Exception:
                pass
    bot.edit_message_text(f"📢 <b>Рассылка готова</b>\n✅ доставлено: {ok}\n"
                          f"🚫 не доставлено: {fail} <i>(заблокировали бота)</i>",
                          admin_chat, status.message_id, parse_mode="HTML")


ALL_TYPES = ["text", "photo", "video", "audio", "voice", "document", "animation", "sticker", "video_note"]


@bot.message_handler(func=lambda m: (admin_state.get(m.from_user.id) or {}).get("await") == "broadcast",
                     content_types=ALL_TYPES)
def on_broadcast_msg(message):
    uid = message.from_user.id
    admin_state[uid] = {"msg": (message.chat.id, message.message_id)}
    bot.reply_to(message, f"Отправить это сообщение всем ({len(STATS['users'])} чел.)?",
                 reply_markup=kb([[("✅  Отправить", "a:send", "success"),
                                   ("Отмена", "a:cancel", "danger")]]))


# ======================= приём аудио =======================
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".opus", ".wma")


def download_audio(uid, file_id, fname):
    """Скачиваем файл как есть — без перекодирования (так бот отвечает сразу).
    ffmpeg дальше сам читает mp3, m4a, ogg, wav и т.д."""
    info = bot.get_file(file_id)
    data = bot.download_file(info.file_path)
    ext = (os.path.splitext(fname)[1] or os.path.splitext(info.file_path or "")[1] or ".mp3").lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,5}", ext):
        ext = ".bin"
    out = tmpname(uid, ext)
    with open(out, "wb") as f:
        f.write(data)
    if probe_dur(out) <= 0:          # не аудио / битый файл
        _rm(out)
        raise RuntimeError("это не похоже на аудиофайл")
    return out


def cleanup_user(uid, keep=()):
    """Удаляем рабочие файлы пользователя (старый трек, история отмены, разделения)."""
    shutil.rmtree(os.path.join(WORK, f"{uid}_sep"), ignore_errors=True)
    pref = f"{uid}_"
    for f in os.listdir(WORK):
        path = os.path.join(WORK, f)
        if f.startswith(pref) and os.path.isfile(path) and path not in keep:
            _rm(path)


def handle_incoming_audio(message, file_id, fname, title="", artist="", thumb_id=None):
    uid = message.from_user.id
    chat = message.chat.id
    touch(message.from_user)
    pending = sessions.get(uid, {}).get("await")
    if uid in sessions and pending in ("merge2", "mash2"):
        if sessions[uid].get("busy"):
            bot.reply_to(message, "⏳ Подожди, ещё обрабатываю прошлое действие")
            return
        sessions[uid]["busy"] = True
        try:
            with queue_wait(chat, LIGHT), Busy(chat, "⏳ Склеиваю…"):
                try:
                    second = download_audio(uid, file_id, fname)
                except Exception as e:
                    log(f"Не скачал второй трек: {e}")
                    bot.reply_to(message, "Не получилось открыть второй трек 😕 (лимит ботов — 20 МБ, "
                                          "нужен звуковой файл). Пришли другой.")
                    return
                do_merge(message, second, "mash" if pending == "mash2" else "merge")
        finally:
            sessions[uid]["busy"] = False
        return
    if (sessions.get(uid) or {}).get("busy"):
        bot.reply_to(message, "⏳ Подожди, ещё обрабатываю прошлый трек — потом пришли новый")
        return
    if not limit_ok(uid, "tracks", chat):
        return
    try:
        bot.send_chat_action(chat, "typing")
    except Exception:
        pass
    try:
        orig = download_audio(uid, file_id, fname)
    except Exception as e:
        log(f"Не скачал файл: {e}")
        bot.reply_to(message, "Не получилось открыть файл 😕\n"
                              "Telegram даёт ботам скачивать файлы до 20 МБ, и это должен быть звук "
                              "(mp3, m4a, wav, ogg, flac).")
        return
    if (sessions.get(uid) or {}).get("busy"):      # пока качали — началась обработка
        _rm(orig)
        bot.reply_to(message, "⏳ Подожди, ещё обрабатываю прошлый трек — потом пришли новый")
        return
    drop_old_menu(uid)
    start_session(chat, uid, orig, fname, title, artist, thumb_id=thumb_id)


def extract_cover(uid, path):
    """Достаём встроенную обложку из песни (mp3/m4a) → квадрат 600×600, или None."""
    out = os.path.join(WORK, f"{uid}_cover{int(time.time() * 1000)}.jpg")
    try:
        run(["-i", path, "-map", "0:v:0", "-frames:v", "1", "-vf",
             "scale=600:600:force_original_aspect_ratio=increase,crop=600:600", "-q:v", "3", out])
        if os.path.exists(out) and os.path.getsize(out) > 1000:
            return out
    except Exception:
        pass
    _rm(out)
    return None


def thumb_cover(uid, thumb_id):
    """Если обложки в файле нет — берём картинку, которую показывает Telegram."""
    if not thumb_id:
        return None
    raw = os.path.join(WORK, f"{uid}_tgthumb{int(time.time() * 1000)}.jpg")
    try:
        info = bot.get_file(thumb_id)
        with open(raw, "wb") as f:
            f.write(bot.download_file(info.file_path))
        return extract_cover(uid, raw)
    except Exception as e:
        log(f"Не скачал обложку из Telegram: {e}")
        return None
    finally:
        _rm(raw)


VERSION_WORDS = re.compile(r"\b(remix|mix|edit|version|cover|slowed|speed|sped|reverb|live|acoustic|"
                           r"instrumental|karaoke|prod|feat|ft|ремикс|версия|кавер)\b", re.I)


def start_session(chat, uid, orig, fname, title="", artist="", cover=None, thumb_id=None):
    """Новый трек в редакторе."""
    keep = (orig, cover) if cover else (orig,)
    cleanup_user(uid, keep=keep)
    count(uid, "tracks")
    base = os.path.join(WORK, f"{uid}_orig{os.path.splitext(orig)[1] or '.mp3'}")
    shutil.move(orig, base)
    cover = cover or extract_cover(uid, base) or thumb_cover(uid, thumb_id)   # обложка песни
    g_artist, g_title, _ = guess_from_fname(fname)
    title = title or read_tag(base, "title") or g_title
    artist = artist or read_tag(base, "artist") or g_artist
    # «Исполнитель - Песня / OST …» в названии → разделяем (точнее, чем канал-загрузчик),
    # но «Песня - Remix» не трогаем
    t_artist, t_title, _ = parse_name(title)
    if t_artist and not (artist and VERSION_WORDS.search(t_title)):
        artist, title = t_artist, t_title
    elif t_title:
        title = t_title if not t_artist else f"{t_artist} - {t_title}"
    sessions[uid] = {
        "orig": base, "base": base, "fname": fname,
        "title": title, "artist": artist,
        "cover": cover, "orig_cover": cover, "await": None, "intensity": "средняя", "xf": "средний",
        "applied": [], "dur": probe_dur(base), "menu_msg": None, "hist": [],
    }
    s = sessions[uid]
    send_studio_button(chat, uid)
    msg = None
    if cover:                                       # карточка с обложкой
        try:
            with open(cover, "rb") as f:
                msg = bot.send_photo(chat, f, caption=caption(uid), parse_mode="HTML",
                                     reply_markup=menu(uid))
        except Exception as e:
            log(f"Карточка с обложкой не отправилась: {e}")
    if msg is None:
        msg = bot.send_message(chat, caption(uid), parse_mode="HTML", reply_markup=menu(uid))
    s["menu_msg"] = (chat, msg.message_id)


@bot.message_handler(content_types=["audio"])
def on_audio(message):
    a = message.audio
    th = getattr(a, "thumbnail", None) or getattr(a, "thumb", None)
    handle_incoming_audio(message, a.file_id, a.file_name or "audio.mp3",
                          a.title or "", a.performer or "", th.file_id if th else None)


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
    touch(message.from_user)
    if sessions[uid].get("busy"):
        bot.reply_to(message, "⏳ Подожди, ещё обрабатываю прошлое действие — потом пришли фото")
        return
    snap = snapshot(sessions[uid])
    try:
        info = bot.get_file(message.photo[-1].file_id)
        data = bot.download_file(info.file_path)
    except Exception as e:
        log(f"Не скачал фото: {e}")
        bot.reply_to(message, "Не получилось скачать фото, пришли ещё раз.")
        return
    stamp = int(time.time() * 1000)
    cov = os.path.join(WORK, f"{uid}_cover_raw{stamp}.jpg")
    with open(cov, "wb") as f:
        f.write(data)
    sq = os.path.join(WORK, f"{uid}_cover{stamp}.jpg")
    try:
        run(["-i", cov, "-vf",
             "scale=600:600:force_original_aspect_ratio=increase,crop=600:600", "-q:v", "3", sq])
        sessions[uid]["cover"] = sq
    except Exception:
        sessions[uid]["cover"] = cov
    sessions[uid]["await"] = None
    remember(uid, snap)
    with busy(uid):
        send_result(message.chat.id, uid, "✓ Обложка")


WELCOME_IMG = os.path.join(HERE, "assets", "welcome.jpg")
_welcome_file_id = [None]


def welcome_text(user):
    name = esc((user.first_name or "друг").strip())
    return (
        f"<b>Привет, {name}!</b> 👋\n"
        "Я — <b>Music Editor</b>, студия обработки музыки прямо в Telegram.\n\n"
        "<blockquote>🎵 <b>Пришли песню</b> — mp3, m4a, wav или голосовое,\n"
        "и выбирай, что с ней сделать.</blockquote>\n"
        "🎚  <b>Эффекты</b> · Slowed, Speed up, 8D, Bass, Reverb\n"
        "🎹  <b>Минус и акапелла</b> · нейросеть\n"
        "📜  <b>Текст песни</b> · на любом языке\n"
        "✂️  <b>Обрезка, обложка, теги, склейка</b>\n"
        "📤  <b>Голосовое и кружок</b>"
    )


def welcome_kb():
    return kb([
        [("🎵  Как начать", "w:how", "primary"), ("✨  Что умею", "w:about", "primary")],
        [("📜  Текст песни", "w:lyrics"), ("🎛  Студия", "w:studio")],
    ])


def send_welcome(chat, user):
    cap, markup = welcome_text(user), welcome_kb()
    try:
        if _welcome_file_id[0]:
            bot.send_photo(chat, _welcome_file_id[0], caption=cap, parse_mode="HTML", reply_markup=markup)
            return
        if os.path.exists(WELCOME_IMG):
            with open(WELCOME_IMG, "rb") as f:
                m = bot.send_photo(chat, f, caption=cap, parse_mode="HTML", reply_markup=markup)
            _welcome_file_id[0] = m.photo[-1].file_id      # дальше — без повторной загрузки
            return
    except Exception as e:
        log(f"Баннер не отправился: {e}")
    bot.send_message(chat, cap, parse_mode="HTML", reply_markup=markup)


WELCOME_PAGES = {
    "how": ("🎵 <b>Как начать</b>\n\n"
            "<b>1.</b> Отправь песню файлом или перешли из любого чата\n"
            "<b>2.</b> Под треком появится меню — выбери раздел\n"
            "<b>3.</b> Каждый эффект присылает новый трек; эффекты складываются\n"
            "<b>4.</b> Ошибся — <b>↶ Отменить</b>; всё заново — <b>↺ Сброс</b>\n"
            "<b>5.</b> Готово — сохрани трек из чата\n\n"
            "<i>Лимит Telegram для ботов — файлы до 20 МБ.</i>"),
    "about": ("✨ <b>Что я умею</b>\n\n"
              "🐌 <b>Slowed</b> — медленнее и глубже, с объёмом\n"
              "⚡ <b>Speed up</b> — быстрее и выше (nightcore)\n"
              "🎧 <b>8D</b> — звук кружит вокруг головы (в наушниках)\n"
              "🔊 <b>Bass</b> · 🌊 <b>Reverb</b> · 📈 <b>Громче</b> · 🎛 <b>EQ</b>\n"
              "🎹 <b>Минус</b> — убираю голос, остаётся музыка\n"
              "🎙 <b>Акапелла</b> — только голос, без музыки\n"
              "📜 <b>Текст</b> — из базы или распознаю по голосу\n"
              "🔗 <b>Склейка</b> и <b>мэшап</b> двух песен\n"
              "📤 <b>Голосовое</b> и <b>кружок</b> из трека"),
    "lyrics": ("📜 <b>Текст песни</b>\n\n"
               "Напиши в чат: <code>Исполнитель - Название</code>\n"
               "Например: <code>Konsta - Ruhim mening</code>\n\n"
               "<i>Или пришли саму песню и нажми «📜 Текст».</i>"),
}


@bot.message_handler(func=lambda m: True, content_types=["text"])
def on_text(message):
    uid = message.from_user.id
    chat = message.chat.id
    txt = (message.text or "").strip()
    touch(message.from_user)
    if txt.startswith("/start") or txt.startswith("/help"):
        send_welcome(chat, message.from_user)
        send_studio_button(chat, uid)
        return
    if txt.startswith("/") or not txt:
        return
    s = sessions.get(uid)
    mode = s.get("await") if s else None
    if message.chat.type != "private" and not mode:
        return                      # в группах не отвечаем на обычную переписку
    if mode in ("title", "artist", "trim") and s.get("busy"):
        bot.reply_to(message, "⏳ Подожди, ещё обрабатываю прошлое действие")
        return
    if mode in ("title", "artist"):
        snap = snapshot(s)
        s[mode] = txt[:120]; s["await"] = None
        remember(uid, snap)
        with busy(uid):
            send_result(chat, uid, "✓ Название" if mode == "title" else "✓ Исполнитель")
    elif mode == "trim":
        with busy(uid):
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
    full = probe_dur(s["base"])
    try:
        parts = re.sub(r"[-–—]", " ", txt.replace(",", ".")).split()
        start, end = parse_time(parts[0]), parse_time(parts[1])
        end = min(end, full) if full else end
        assert end - start >= 1 and start >= 0
    except Exception:
        bot.reply_to(message, f"Формат: начало конец. Пример:  0:15 1:20  (или 15 80)\n"
                              f"Длина трека {fmt_dur(full)}, отрезок — минимум 1 секунда.")
        return
    out = tmpname(uid)
    snap = snapshot(s)
    try:
        with queue_wait(message.chat.id, LIGHT):
            run(["-ss", str(start), "-to", str(end), "-i", s["base"],
                 "-map", "0:a:0", *MP3, out])
    except Exception as e:
        log(f"Обрезка не удалась: {e}")
        _rm(out)
        bot.reply_to(message, "⚠️ Не получилось обрезать. Проверь время и попробуй ещё раз.")
        return
    _swap_base(s, out); s["await"] = None
    remember(uid, snap); count(uid, "actions", "Обрезка")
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


def text_chunks(text, limit=3600):
    """Режем текст на сообщения; длину считаем уже после HTML-экранирования (& → &amp;)."""
    L = lambda x: len(esc(x))
    out, cur = [], ""
    for line in text.splitlines():
        while L(line) > limit:
            if cur:
                out.append(cur); cur = ""
            cut = limit // 6                      # худший случай: каждый символ → 6 знаков
            while cut < len(line) and L(line[:cut + 50]) <= limit:
                cut += 50
            out.append(line[:cut]); line = line[cut:]
        if L(cur) + L(line) + 1 > limit:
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
    try:
        bot.send_chat_action(chat, "typing")
    except Exception:
        pass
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
def ff_stderr(args):
    p = subprocess.run([FFMPEG, "-hide_banner", "-nostats", *args],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.stderr.decode("utf-8", "replace")


def lufs(path):
    """Громкость трека (LUFS) — чтобы на стыке не было скачка громкости."""
    m = re.search(r'"input_i"\s*:\s*"(-?[\d.]+)"',
                  ff_stderr(["-i", path, "-af", "loudnorm=print_format=json", "-f", "null", "-"]))
    try:
        v = float(m.group(1))
        return v if -70 < v < 5 else None
    except Exception:
        return None


def beats(path, offset=0.0, duration=None):
    """(bpm, [времена долей]) через librosa, или (None, [])."""
    if not HAVE_LIBROSA:
        return None, []
    try:
        y, sr = librosa.load(path, mono=True, offset=max(0.0, offset), duration=duration)
        tempo, fr = librosa.beat.beat_track(y=y, sr=sr)
        t = float(_np.ravel(tempo)[0])
        times = [float(x) + max(0.0, offset) for x in librosa.frames_to_time(fr, sr=sr)]
        return (t if 40 < t < 220 else None), times
    except Exception as e:
        log(f"librosa: {e}")
        return None, []


def detect_bpm(path):
    return beats(path, 0, 90)[0]


def prep_track(uid, src, gain_db=0.0, tempo=1.0, trim_start=True, trim_end=True):
    """Подготовка к склейке: убрать тишину по краям, подогнать громкость и темп → wav."""
    f = ["aformat=sample_rates=44100:channel_layouts=stereo"]
    th = "start_periods=1:start_threshold=-50dB:start_silence=0.05"
    if trim_start:
        f.append(f"silenceremove={th}")
    if trim_end:
        f += ["areverse", f"silenceremove={th}", "areverse"]
    if abs(tempo - 1) > 0.005:
        f.append(f"atempo={tempo:.4f}")
    if abs(gain_db) > 0.3:
        f.append(f"volume={gain_db:.2f}dB")
    out = tmpname(uid, ".wav")
    run(["-i", src, "-map", "0:a:0", "-af", ",".join(f), out])
    return out


def smart_merge(uid, a_src, b_src, xf_target, mode="merge"):
    """«Умная» склейка как у диджея. Возвращает (путь, список заметок)."""
    notes, tmp = [], []
    try:
        # 1) громкость второй песни подгоняем под первую
        la, lb = lufs(a_src), lufs(b_src)
        gain = max(-12.0, min(12.0, la - lb)) if (la is not None and lb is not None) else 0.0
        if abs(gain) > 0.3:
            notes.append("громкость выровнена")
        a = prep_track(uid, a_src, trim_start=False, trim_end=True)
        b = prep_track(uid, b_src, gain, trim_start=True, trim_end=(mode != "merge"))
        tmp += [a, b]
        notes.append("тишина убрана")
        # 2) темп второй под первую (если есть librosa)
        ba, bb = detect_bpm(a), detect_bpm(b)
        if ba and bb:
            k, tempo = ba / bb, 1.0
            for cand in (k, k * 2, k / 2):        # учитываем «двойной/половинный» темп
                if 0.85 <= cand <= 1.18:
                    tempo = cand
                    break
            if abs(tempo - 1) > 0.01:
                b2 = prep_track(uid, b, tempo=tempo, trim_start=False, trim_end=False)
                tmp.append(b2); b = b2
                notes.append(f"темп {bb:.0f}→{ba:.0f} BPM")
        da, db = probe_dur(a), probe_dur(b)
        out = tmpname(uid)

        if mode == "mash":
            # одновременно: выравниваем первые доли
            _, bta = beats(a, 0, 30)
            _, btb = beats(b, 0, 30)
            delay = 0
            if bta and btb:
                delay = max(0.0, bta[0] - btb[0])
                notes.append("доли совмещены")
            run(["-i", a, "-i", b, "-filter_complex",
                 f"[1:a]adelay={int(delay*1000)}|{int(delay*1000)},volume=0.85[y];"
                 "[0:a][y]amix=inputs=2:duration=longest:normalize=0,dynaudnorm=f=250:g=15",
                 *MP3, out])
            return out, notes

        # 3) длина перехода — целое число тактов, если знаем темп
        X = max(2.0, min(xf_target, da / 2, db / 2))
        t0, b0 = da - X, 0.0
        bpm_a, bta = beats(a, max(0.0, da - 45), 45)
        if bpm_a and len(bta) > 4:
            bar = 4 * 60.0 / bpm_a
            X = max(bar, round(X / bar) * bar)
            X = min(X, da / 2, db / 2)
            t0 = min(bta, key=lambda x: abs(x - (da - X)))      # вход перехода — на долю
            _, btb = beats(b, 0, 20)
            if btb and btb[0] < 6:
                b0 = btb[0]                                      # вторая песня — с первой доли
            notes.append("переход в такт")
        t0 = max(0.0, min(t0, da - 0.5))
        # 4) переход: плавные кривые громкости, вторая песня входит без баса,
        #    бас «переключается» в конце перехода — без каши и провала громкости
        g = (f"[0:a]asplit=2[A1][A2];[1:a]asplit=2[B1][B2];"
             f"[A1]atrim=0:{t0:.3f},asetpts=PTS-STARTPTS[a1];"
             f"[A2]atrim={t0:.3f},asetpts=PTS-STARTPTS,apad=whole_dur={X:.3f},atrim=0:{X:.3f},"
             f"afade=t=out:st=0:d={X:.3f}:curve=qsin[a2];"
             f"[B1]atrim={b0:.3f}:{b0 + X:.3f},asetpts=PTS-STARTPTS,highpass=f=160,"
             f"afade=t=in:st=0:d={X:.3f}:curve=qsin[b1];"
             f"[B2]atrim={b0 + X:.3f},asetpts=PTS-STARTPTS[b2];"
             f"[a2][b1]amix=inputs=2:normalize=0:duration=longest[m];"
             f"[a1][m][b2]concat=n=3:v=0:a=1[out]")
        run(["-i", a, "-i", b, "-filter_complex", g, "-map", "[out]", *MP3, out])
        notes.insert(0, f"переход {X:.0f} с")
        return out, notes
    finally:
        for f in tmp:
            _rm(f)


def do_merge(message, second_path, mode="merge"):
    uid = message.from_user.id
    s = sessions[uid]
    snap = snapshot(s)
    try:
        out, notes = smart_merge(uid, s["base"], second_path, XF[s.get("xf", "средний")], mode)
    except Exception as e:
        log(f"Склейка не удалась: {e}")
        bot.send_message(message.chat.id, "⚠️ Не получилось склеить. Попробуй другой трек.")
        s["await"] = None
        _rm(second_path)
        return
    _swap_base(s, out)
    s["await"] = None
    _rm(second_path)
    remember(uid, snap); count(uid, "actions", "Мэшап" if mode == "mash" else "Склейка")
    s["applied"].append("мэшап" if mode == "mash" else "склейка")
    send_result(message.chat.id, uid, "<i>✨ " + esc(" · ".join(notes)) + "</i>")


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


# ======================= запуск эффектов (кнопки и мини-приложение) =======================
NEURAL = ("minus", "vocals")


def apply_effects(chat, uid, names):
    """Применяет цепочку эффектов как ОДИН шаг (одна отмена)."""
    s = sessions[uid]
    names = [n for n in names if n in FX_NAMES][:12]
    if not DEMUCS and "vocals" in names:
        bot.send_message(chat, "Акапелла работает через нейросеть Demucs — она не установлена.")
        names = [n for n in names if n != "vocals"]
    if not names:
        return
    neural = bool(DEMUCS) and any(n in NEURAL for n in names)
    if neural and not limit_ok(uid, "heavy", chat):
        return
    snap = snapshot(s)
    labels = []
    gate = HEAVY if neural else LIGHT
    text = "🎤 <b>Отделяю голос от музыки</b>" if neural else "⏳ Обрабатываю…"
    try:
        with queue_wait(chat, gate, skip=neural and s.get("prefetching")):
            with Busy(chat, text, uid=uid if neural else None):
                for n in names:
                    lbl = do_effect(uid, n)
                    if lbl and lbl != "NO_DEMUCS":
                        labels.append(lbl)
    except Exception:
        restore(s, snap)            # цепочка сломалась — откатываем целиком
        raise
    if labels:
        s["applied"] += labels
        remember(uid, snap)
        for l in labels:
            count(uid, "actions", l)
        send_result(chat, uid)


def do_undo(chat, uid):
    if undo(uid):
        send_result(chat, uid, "↶ Отменил последний шаг")
    else:
        bot.send_message(chat, "Отменять нечего — это исходный трек.")


def do_reset(chat, uid):
    s = sessions[uid]
    if s["base"] == s["orig"] and s.get("cover") == s.get("orig_cover") and not s.get("applied"):
        bot.send_message(chat, "Это и так оригинал 🙂")
        return
    snap = snapshot(s)
    _swap_base(s, s["orig"])
    s.update(cover=s.get("orig_cover"), applied=[], **{"await": None})
    remember(uid, snap)
    send_result(chat, uid, "↺ Вернул оригинал  ·  <i>«Отменить» вернёт правки</i>")


def do_export(chat, uid, kind):
    with queue_wait(chat, LIGHT), \
            Busy(chat, "⏳ Готовлю…", "record_voice" if kind == "voice" else "record_video_note"):
        (export_voice if kind == "voice" else export_note)(chat, uid)
    count(uid, "actions", "Голосовое" if kind == "voice" else "Кружок")


def do_asr(chat, uid):
    if not limit_ok(uid, "heavy", chat):
        return
    with queue_wait(chat, HEAVY, skip=sessions[uid].get("prefetching")):
        transcribe_track(chat, uid)
    count(uid, "actions", "Текст по голосу")


# ======================= мини-приложение «Студия» =======================
def studio_url(uid):
    s = sessions.get(uid) or {}
    q = {"n": int(bool(DEMUCS)), "w": int(bool(WHISPER))}
    if s:
        q.update(t=(s.get("title") or "")[:60], a=(s.get("artist") or "")[:60],
                 d=fmt_dur(s.get("dur")), i=s.get("intensity", "средняя"),
                 h=" → ".join((s.get("applied") or [])[-4:])[:80])
    return WEBAPP_URL + ("&" if "?" in WEBAPP_URL else "?") + urllib.parse.urlencode(q)


def send_studio_button(chat, uid):
    """Кнопка «🎛 Студия» внизу экрана (открывает мини-приложение)."""
    if not WEBAPP_URL.startswith("https://"):
        return
    m = types.ReplyKeyboardMarkup(resize_keyboard=True, is_persistent=True)
    m.add(types.KeyboardButton("🎛  Студия", web_app=types.WebAppInfo(studio_url(uid))))
    text = "🎛 Студия обновлена — кнопка внизу" if uid in sessions else "🎛 Студия — кнопка внизу"
    try:
        bot.send_message(chat, text, reply_markup=m, disable_notification=True)
    except Exception as e:
        log(f"Не смог отправить кнопку студии: {e}")


@bot.message_handler(content_types=["web_app_data"])
def on_webapp(message):
    uid, chat = message.from_user.id, message.chat.id
    touch(message.from_user)
    try:
        data = json.loads(message.web_app_data.data)
        assert isinstance(data, dict)
    except Exception:
        return
    if uid not in sessions:
        bot.send_message(chat, "Сначала пришли песню 🎵")
        return
    s = sessions[uid]
    if s.get("busy"):
        bot.send_message(chat, "⏳ Подожди, ещё обрабатываю прошлое действие")
        return
    if isinstance(data.get("int"), str) and data["int"] in INT:
        s["intensity"] = data["int"]
    act = data.get("act")
    s["busy"] = True
    try:
        if act == "undo":
            do_undo(chat, uid)
        elif act == "reset":
            do_reset(chat, uid)
        elif act == "lyrics":
            send_lyrics(chat, uid)
        elif act == "asr" and WHISPER:
            do_asr(chat, uid)
        elif act in ("voice", "note"):
            do_export(chat, uid, act)
        elif act == "merge":
            bot.send_message(chat, "🔗 <b>Склейка</b> — выбери вариант:", parse_mode="HTML",
                             reply_markup=menu(uid, "merge"))
        else:
            chain = []
            if data.get("vocal") in NEURAL:
                chain.append(data["vocal"])       # сначала отделяем голос — так чище
            chain += [x for x in (data.get("fx") or []) if isinstance(x, str)]
            apply_effects(chat, uid, chain)
    except Exception as e:
        log(f"Ошибка мини-приложения {data}: {e}")
        bot.send_message(chat, "⚠️ Не получилось обработать. Попробуй ещё раз.")
    finally:
        s["busy"] = False


# ======================= кнопки =======================
@bot.callback_query_handler(func=lambda c: True)
def on_cb(c):
    uid = c.from_user.id
    chat = c.message.chat.id
    act = c.data or ""
    touch(c.from_user)
    if act.startswith("a:"):
        if is_admin(uid):
            admin_cb(c, act[2:])
        else:
            bot.answer_callback_query(c.id)
        return

    if act.startswith("w:"):
        bot.answer_callback_query(c.id)
        page = act[2:]
        if page == "studio":
            if WEBAPP_URL.startswith("https://"):
                send_studio_button(chat, uid)
            else:
                bot.send_message(chat, "🎛 Студия скоро появится. А пока — всё доступно кнопками под треком.")
        elif page in WELCOME_PAGES:
            bot.send_message(chat, WELCOME_PAGES[page], parse_mode="HTML")
        return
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

    heavy = kind in ("fx", "x") or act in ("ly:asr", "do:undo", "do:reset", "do:done")
    if heavy and s.get("busy"):
        bot.answer_callback_query(c.id, "⏳ Подожди, ещё обрабатываю прошлое действие")
        return
    bot.answer_callback_query(c.id)
    if heavy:
        s["busy"] = True
    try:
        if kind == "fx" and arg in FX_NAMES:
            apply_effects(chat, uid, [arg])
        elif kind == "m":
            s["await"] = "merge2" if arg == "merge" else "mash2"
            if arg == "merge":
                txt = ("🔗 Пришли <b>второй трек</b> — приклею его после текущего.\n\n"
                       "<blockquote>✨ Выровняю громкость, уберу тишину и сделаю плавный "
                       "диджейский переход: вторая песня входит мягко, бас переключается "
                       "в конце перехода." + (" Подгоню темп и попаду в такт." if HAVE_LIBROSA else "")
                       + "</blockquote>")
            else:
                txt = ("🎚 Пришли <b>второй трек</b> — наложу на текущий, будут звучать одновременно."
                       + ("\n<i>Подгоню темп и совмещу доли.</i>" if HAVE_LIBROSA else ""))
            prompt(chat, uid, txt, s["await"])
        elif kind == "t":
            if arg == "title":
                prompt(chat, uid, "Пришли новое <b>название</b>:", "title")
            elif arg == "artist":
                prompt(chat, uid, "Пришли нового <b>исполнителя</b>:", "artist")
            else:
                prompt(chat, uid, "Пришли <b>фото</b> — станет обложкой.", "cover")
        elif kind == "x":
            do_export(chat, uid, arg)
        elif act == "do:trim":
            prompt(chat, uid, f"Пришли отрезок: <code>начало конец</code>\n"
                              f"Например: <code>0:15 1:20</code>  ·  длина трека {fmt_dur(probe_dur(s['base']))}",
                   "trim")
        elif act == "do:lyrics":
            send_lyrics(chat, uid)
        elif act == "ly:ask":
            prompt(chat, uid, "Напиши: <code>Исполнитель - Название</code>", "lyrics_q")
        elif act == "ly:asr":
            do_asr(chat, uid)
        elif act == "do:undo":
            do_undo(chat, uid)
        elif act == "do:cancel":
            s["await"] = None
            try:
                bot.delete_message(chat, c.message.message_id)
            except Exception:
                pass
        elif act == "do:reset":
            do_reset(chat, uid)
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
    while True:
        try:
            me = bot.get_me()
            break
        except Exception as e:
            print(f"Не могу подключиться к Telegram ({e}). Проверь интернет и токен. Повтор через 10 сек…")
            time.sleep(10)
    try:
        bot.set_my_commands([types.BotCommand("start", "Как пользоваться"),
                             types.BotCommand("myid", "Мой ID")])
    except Exception:
        pass
    print("=" * 56)
    print(f"  Song-бот @{me.username} запущен.")
    print(f"  ffmpeg: {FFMPEG}")
    print(f"  Подбор темпа (librosa):   {'ВКЛ' if HAVE_LIBROSA else 'выкл'}")
    print(f"  Минус/акапелла (Demucs):  {'ВКЛ (' + ' '.join(DEMUCS) + ')' if DEMUCS else 'выкл'}")
    print(f"  Текст по голосу (Whisper): {'ВКЛ (' + ' '.join(WHISPER) + ', ' + WHISPER_MODEL + ')' if WHISPER else 'выкл'}")
    print("  Текст из базы (LRCLIB):   ВКЛ")
    print(f"  Мини-приложение «Студия»: {'ВКЛ' if WEBAPP_URL.startswith('https://') else 'выкл'}")
    print(f"  Админы: {', '.join(map(str, ADMINS)) or 'не заданы (напиши боту /myid)'}")
    print(f"  Лимиты в день: {LIMIT_TRACKS or '∞'} песен, {LIMIT_HEAVY or '∞'} нейросеть"
          f" · одновременно {PARALLEL}")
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
