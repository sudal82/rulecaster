r"""하단 점수바(tving) 구간에서 'HOME RUN' 그래픽이 뜬 시각 찾기 → eval_cache/hr.json
실행: backend\.venv\Scripts\python.exe -X utf8 tools\scan_hr.py"""
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import gentle  # noqa: E402
import cv2  # noqa: E402
sys.path.insert(0, str(ROOT / "backend"))
from pipeline import live, scoreboard as sb  # noqa: E402

ARROW = sb.load_roi(ROOT / "backend/data/roi/tving.json")["regions"]["half_arrow"]["box"]

CL = {"real": "ks4_first5min", "heldout": "ks4_5to10min", "test2": "ks4_10to15min", "test3": "ks4_15to20min", "test7": "ks1_5to10min", "test8": "po1_5to10min", "test9c": "wc1_5to10min", "test10": "spo1_5to10min"}
cv2.setNumThreads(1)
live._light_ocr()
out = {}
for k, v in CL.items():
    c = cv2.VideoCapture(str(ROOT / f"videos/{v}.mp4"))
    fps, hits, n, i = c.get(5), [], 0, 0
    t0 = time.time()
    for t in range(0, 300):
        c.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, f = c.read()
        if not ok:
            break
        w = time.time()
        x = live.hr_text(f, sb._arrow_half(sb._crop(f, ARROW)) is None)
        n += x is not None
        if x:
            hits.append((t, x))
        gentle.rest(time.time() - w)
    out[k] = hits
    print(k, "OCR", n, f"{time.time() - t0:.0f}초", hits, flush=True)
(ROOT / "eval_cache/hr.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
