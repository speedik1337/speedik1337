# -*- coding: utf-8 -*-
"""
Распознавание текста песни по голосу (faster-whisper). Запускается ботом
в отдельном Python 3.12:   python transcribe.py <audio.wav> [model] [language]
Печатает:  LANG:<код языка>  и дальше строки текста.
"""
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from faster_whisper import WhisperModel


def main():
    path = sys.argv[1]
    size = sys.argv[2] if len(sys.argv) > 2 else "small"
    lang = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] else None
    model = WhisperModel(size, device="cpu", compute_type="int8")
    segments, info = model.transcribe(path, language=lang, beam_size=5, vad_filter=True,
                                      condition_on_previous_text=False)
    print(f"LANG:{info.language}", flush=True)
    last = None
    for seg in segments:
        line = seg.text.strip()
        if line and line != last:      # убираем повторы-«залипания»
            print(line, flush=True)
        last = line


if __name__ == "__main__":
    main()
