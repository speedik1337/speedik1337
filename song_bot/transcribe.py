# -*- coding: utf-8 -*-
"""
Распознавание текста песни по голосу (faster-whisper). Запускается ботом
в отдельном Python 3.12:   python transcribe.py <audio.wav> [model] [language|auto] [beam]
stdout:  LANG:<код языка>  и дальше строки текста.   stderr:  PROG:<проценты>
"""
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import wave

import numpy as np
from faster_whisper import WhisperModel


def load_wav(path):
    """Читаем 16 кГц моно wav (его готовит бот через ffmpeg) — без PyAV,
    у которого бывают несовместимые версии."""
    with wave.open(path, "rb") as w:
        ch, width, frames = w.getnchannels(), w.getsampwidth(), w.readframes(w.getnframes())
    if width != 2:
        raise RuntimeError("ожидался 16-битный wav")
    a = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a


def main():
    path = sys.argv[1]
    size = sys.argv[2] if len(sys.argv) > 2 else "small"
    lang = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] not in ("", "auto") else None
    beam = int(sys.argv[4]) if len(sys.argv) > 4 else 3
    model = WhisperModel(size, device="cpu", compute_type="int8",
                         cpu_threads=os.cpu_count() or 2)
    segments, info = model.transcribe(load_wav(path), language=lang, beam_size=beam, vad_filter=True,
                                      condition_on_previous_text=False)
    print(f"LANG:{info.language}", flush=True)
    total = info.duration or 1
    last = None
    for seg in segments:
        print(f"PROG:{min(99, int(seg.end / total * 100))}", file=sys.stderr, flush=True)
        line = seg.text.strip()
        if line and line != last:      # убираем повторы-«залипания»
            print(line, flush=True)
        last = line


if __name__ == "__main__":
    main()
