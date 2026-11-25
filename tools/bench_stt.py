r"""
실시간과 같은 조건으로 12구간을 받아써 방식별로 저장 → eval_cache/live_stt/<방식>/<구간>.json
  (브라우저에서 0.5초씩 들어오는 소리를 live.py와 같은 규칙으로 끊음. 앞으로 나올 소리는 쓰지 않음)
실행:  backend\.venv\Scripts\python.exe -X utf8 tools\bench_stt.py [방식 ...]
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gentle  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from faster_whisper import WhisperModel  # noqa: E402
from pipeline import stt  # noqa: E402

CLIPS = {"real": "ks4_first5min", "heldout": "ks4_5to10min", "test2": "ks4_10to15min", "test3": "ks4_15to20min", "test4": "ks5_first5min", "test5": "ks3_first5min",
         "test6": "ks2_5to10min", "test7": "ks1_5to10min", "test8": "po1_5to10min", "test9a": "po2_5to10min", "test9b": "spo2_5to10min", "test9c": "wc1_5to10min"}
RATE = 16000
WORK = []
HOT = "볼넷 헛스윙 삼진 루킹 삼진 몸에 맞는 볼 희생번트 희생플라이 병살타 도루 폭투 실책 적시타 2루타 홈런 땅볼 뜬공 아웃 만루 투수 타자"
BASE = dict(language="ko", vad_filter=True, beam_size=5, temperature=0.0, condition_on_previous_text=False, log_prob_threshold=None, no_speech_threshold=None)
CONF = {
    "now": ({}, "chunk"),
    "prompt": ({"initial_prompt": "프로야구 중계 해설입니다.", "no_repeat_ngram_size": 4}, "chunk"),
    "hot": ({"hotwords": HOT, "no_repeat_ngram_size": 4}, "chunk"),
    "slide": ({"no_repeat_ngram_size": 4}, "slide"),
    "slide_prompt": ({"initial_prompt": "프로야구 중계 해설입니다.", "no_repeat_ngram_size": 4}, "slide"),
    "slide24": ({"no_repeat_ngram_size": 4}, "slide24"),
    "slide24_long": ({"no_repeat_ngram_size": 4, "initial_prompt": stt.PROMPT}, "slide24"),
    "slide24_novad": ({"no_repeat_ngram_size": 4, "vad_filter": False, "no_speech_threshold": 0.6}, "slide24"),
    "turbo": ({}, "chunk"),
    "turbo_prompt": ({"initial_prompt": "프로야구 중계 해설입니다.", "no_repeat_ngram_size": 4}, "chunk"),
    "slide_hot": ({"hotwords": HOT, "no_repeat_ngram_size": 4}, "slide"),
}


def chunks(audio):
    """live.py와 같은 끊기: 8초 또는 (4초 이상 + 조용함)"""
    step, start, i = RATE // 2, 0, 0
    while i < len(audio):
        i = min(i + step, len(audio))
        n = i - start
        tail = audio[max(start, i - RATE // 3):i]
        if n >= 8 * RATE or (n >= 4 * RATE and np.sqrt((tail ** 2).mean()) < 0.02) or i == len(audio):
            yield start, i
            start = i


def run_chunk(m, audio, kw):
    out = []
    for a, b in chunks(audio):
        if b - a < RATE:
            continue
        t0 = time.time()
        segs = list(m.transcribe(audio[a:b], **{**BASE, **kw})[0])
        WORK.append(time.time() - t0)
        gentle.rest(time.time() - t0)
        for s in segs:
            t = stt.normalize(s.text.strip())
            if t:
                out.append({"start": a / RATE + s.start, "end": a / RATE + s.end, "text": t, "at": b / RATE})
    return out


def run_slide(m, audio, kw, win=12, step=5, keep=1.0):
    """겹치는 창: step초마다 최근 win초를 다시 받아써, 앞에서 확정한 시각 뒤에 시작하는 문장만 냄.
    창 끝에 걸린 문장(끝이 창 끝 keep초 안)은 다음 창에서 다시 들음 → 낱말이 조각 경계에서 잘리지 않음"""
    out, done, i = [], 0.0, 0
    total = len(audio) / RATE
    while i / RATE < total:
        i = min(i + step * RATE, len(audio))
        a = max(0, i - win * RATE)
        t0 = time.time()
        segs = list(m.transcribe(audio[a:i], **{**BASE, **kw})[0])
        gentle.rest(time.time() - t0)
        last = i >= len(audio)
        for s in segs:
            st, en = a / RATE + s.start, a / RATE + s.end
            if st < done - 0.4:
                continue
            if not last and en > i / RATE - keep and st > a / RATE + 1.5:
                break
            t = stt.normalize(s.text.strip())
            if t:
                out.append({"start": st, "end": en, "text": t, "at": i / RATE})
            done = max(done, en)
        if last:
            break
    return out


def main(names):
    import ctypes
    import os
    d = Path(os.getenv("LOCALAPPDATA", "")) / "Programs/Ollama/lib/ollama/cuda_v12"
    os.add_dll_directory(str(d))
    os.environ["PATH"] = f"{d}{os.pathsep}{os.environ['PATH']}"
    ctypes.CDLL(str(d / "cublas64_12.dll"))
    big = any(n.startswith("turbo") for n in names)
    m = WhisperModel(str(ROOT / "data_ext/whisper-large-v3-turbo") if big else "small", device="cuda", compute_type="int8_float16", cpu_threads=2)
    audio = {k: stt._decode_audio(ROOT / "videos" / f"{v}.mp4") for k, v in CLIPS.items()}
    for n in names:
        kw, how = CONF[n]
        t0 = time.time()
        for k, a in audio.items():
            p = ROOT / "eval_cache" / "live_stt" / n / f"{k}.json"
            if p.exists():
                continue
            segs = run_chunk(m, a, kw) if how == "chunk" else run_slide(m, a, kw, win=24 if how == "slide24" else 12, step=4 if how == "slide24" else 5)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(segs, ensure_ascii=False), encoding="utf-8")
        if WORK:
            w = sorted(WORK)
            print(n, f"조각 {len(w)}개, 받아쓰기 평균 {sum(w) / len(w):.2f}초, 95% {w[int(len(w) * .95)]:.2f}초, 최대 {w[-1]:.2f}초", flush=True)
            WORK.clear()
        print(n, f"{time.time() - t0:.0f}초 / {sum(len(a) for a in audio.values()) / RATE:.0f}초", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:] or list(CONF))
