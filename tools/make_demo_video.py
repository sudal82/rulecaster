"""
파이프라인 점검용 합성 '중계' 영상 생성기

실제 중계 영상 없이도 백엔드 전체 흐름(스코어보드 인식 → 이벤트 감지 → 자막)을 시험할 수 있도록
가상 경기의 스코어버그를 그린 영상(demo.webm)과 해설 자막(demo.srt), 그에 맞는 ROI(demo.json)를 만듭니다.

    python tools/make_demo_video.py            # → tools/out/demo.webm, demo.srt / backend/data/roi/demo.json
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
ROI_PATH = ROOT.parent / "backend" / "data" / "roi" / "demo.json"
W, H, FPS = 1280, 720, 10

# (시각, 상태 변경분, 해설) — 실제 중계처럼 3아웃이 되면 곧바로 다음 반 이닝으로 넘어감
SCRIPT = [
    (0, {}, "7회말, 레드의 공격이 시작됩니다. 선두타자 타석에 들어섭니다."),
    (4, {"balls": 1}, "초구 바깥쪽으로 빠지는 볼."),
    (8, {"strikes": 1}, "몸쪽 꽉 찬 스트라이크."),
    (12, {"strikes": 2}, "파울. 투 스트라이크가 됩니다."),
    (17, {}, "또 파울! 끈질기게 커트해냅니다."),
    (22, {"balls": 2}, "아, 피치클락 위반입니다. 투수에게 볼이 하나 주어집니다."),
    (28, {"balls": 0, "strikes": 0, "bases": [1, 0, 0]}, "헛스윙 삼진! 아 그런데 공이 뒤로 빠졌어요, 타자 1루로 전력질주! 세이프!"),
    (34, {}, "다음 타자 타석에. 1루 주자 리드 폭을 넓힙니다."),
    (39, {"bases": [1, 1, 0]}, "아 몸쪽 공에 맞습니다. 몸에 맞는 공으로 출루합니다."),
    (46, {"balls": 1}, "초구는 볼."),
    (52, {"balls": 0, "outs": 1}, "높이 뜬 공! 유격수 손을 듭니다. 인필드플라이 선언됩니다, 타자 아웃."),
    (59, {"bases": [0, 1, 1]}, "투수 셋포지션에서... 아 멈칫합니다! 보크! 주자들 한 베이스씩 진루합니다."),
    (66, {"strikes": 1}, "ABS 판정 스트라이크! 존 상단에 살짝 걸쳤습니다."),
    (72, {"strikes": 0, "outs": 2, "bases": [0, 0, 1], "home": 3}, "외야 깊은 뜬공, 중견수 잡습니다! 3루 주자 태그업, 홈으로! 세이프! 희생플라이로 동점!"),
    (80, {"balls": 1}, "다음 타자 상대로 볼."),
    (84, {"balls": 2}, "볼 투."),
    (88, {"balls": 3}, "볼 쓰리. 투수 흔들립니다."),
    (94, {"balls": 0, "bases": [1, 0, 1]}, "볼넷! 1루로 걸어나갑니다."),
    (100, {"balls": 1, "bases": [0, 1, 1]}, "원바운드 공을 포수가 놓칩니다! 폭투, 1루 주자 2루까지."),
    (106, {"balls": 0, "outs": 0, "bases": [0, 0, 0], "inning": 8, "half": "top"}, "땅볼! 유격수 잡아서 2루 베이스 터치, 포스아웃! 공수가 바뀝니다."),
    (113, {}, "8회초, 3대3 동점에서 블루의 공격입니다."),
]
DURATION = 118

# ---- 스코어버그 레이아웃 (픽셀) ----
PANEL = (30, 30, 430, 100)
AWAY_SCORE = (140, 38, 50, 40)
HOME_SCORE = (140, 83, 50, 40)
INNING = (206, 60, 40, 34)
HALF_TOP = (214, 40, 24, 18)
HALF_BOTTOM = (214, 100, 24, 18)
PIP_R = 8
BALLS = [(300, 55), (325, 55), (350, 55)]
STRIKES = [(300, 80), (325, 80)]
OUTS = [(300, 105), (325, 105)]
BASES = [(422, 80), (400, 58), (378, 80)]  # 1루, 2루, 3루
BASE_R = 10

GRAY = (70, 70, 70)
COL = {"ball": (132, 220, 61), "strike": (51, 204, 255), "out": (95, 90, 255), "base": (51, 204, 255)}


def states():
    s = {"inning": 7, "half": "bottom", "balls": 0, "strikes": 0, "outs": 0, "bases": [0, 0, 0], "away": 3, "home": 2}
    out = []
    for t, patch, text in SCRIPT:
        s = {**s, **patch}
        out.append((t, dict(s), text))
    return out


def draw(frame: np.ndarray, s: dict, t: float):
    # 배경: 잔디 + 움직이는 공 (정지 화면이 아니라는 표시)
    frame[:] = (43, 110, 50)
    cv2.circle(frame, (W // 2, H + 260), 620, (82, 132, 183), -1)
    cv2.circle(frame, (W // 2, H + 260), 500, (43, 110, 50), -1)
    bx = int(W / 2 + 300 * np.sin(t * 1.3))
    cv2.circle(frame, (bx, 420), 9, (245, 245, 245), -1)
    cv2.putText(frame, "RULECASTER SYNTHETIC FEED", (W - 470, H - 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 220, 200), 2)

    x, y, w, h = PANEL
    cv2.rectangle(frame, (x, y), (x + w, y + h), (25, 20, 15), -1)
    cv2.putText(frame, "BLU", (45, 68), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (240, 240, 240), 2)
    cv2.putText(frame, "RED", (45, 113), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (240, 240, 240), 2)
    cv2.putText(frame, str(s["away"]), (152, 70), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    cv2.putText(frame, str(s["home"]), (152, 115), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    cv2.putText(frame, str(s["inning"]), (214, 88), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    top_on = s["half"] == "top"
    tx, ty, tw, th = HALF_TOP
    cv2.fillPoly(frame, [np.array([(tx, ty + th), (tx + tw, ty + th), (tx + tw // 2, ty)])], (240, 240, 240) if top_on else (60, 60, 60))
    bx_, by, bw, bh = HALF_BOTTOM
    cv2.fillPoly(frame, [np.array([(bx_, by), (bx_ + bw, by), (bx_ + bw // 2, by + bh)])], (60, 60, 60) if top_on else (240, 240, 240))
    for label, yy in (("B", 61), ("S", 86), ("O", 111)):
        cv2.putText(frame, label, (268, yy), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (160, 160, 160), 1)
    for i, c in enumerate(BALLS):
        cv2.circle(frame, c, PIP_R, COL["ball"] if i < s["balls"] else GRAY, -1)
    for i, c in enumerate(STRIKES):
        cv2.circle(frame, c, PIP_R, COL["strike"] if i < s["strikes"] else GRAY, -1)
    for i, c in enumerate(OUTS):
        cv2.circle(frame, c, PIP_R, COL["out"] if i < s["outs"] else GRAY, -1)
    for on, (cx, cy) in zip(s["bases"], BASES):
        pts = np.array([(cx, cy - BASE_R), (cx + BASE_R, cy), (cx, cy + BASE_R), (cx - BASE_R, cy)])
        cv2.fillPoly(frame, [pts], COL["base"] if on else GRAY)


def rel(box):
    x, y, w, h = box
    return [round(x / W, 4), round(y / H, 4), round(w / W, 4), round(h / H, 4)]


def circle_box(c, r):
    return rel((c[0] - r + 2, c[1] - r + 2, 2 * r - 4, 2 * r - 4))


def write_roi():
    regions = {
        "away_score": {"box": rel(AWAY_SCORE), "mode": "digits"},
        "home_score": {"box": rel(HOME_SCORE), "mode": "digits"},
        "inning": {"box": rel(INNING), "mode": "digits"},
        "half_top": {"box": rel(HALF_TOP), "mode": "bright"},
        "half_bottom": {"box": rel(HALF_BOTTOM), "mode": "bright"},
    }
    for name, pts in (("ball", BALLS), ("strike", STRIKES), ("out", OUTS)):
        for i, c in enumerate(pts):
            regions[f"{name}{i + 1}"] = {"box": circle_box(c, PIP_R), "mode": "color"}
    for i, c in enumerate(BASES):
        regions[f"base{i + 1}"] = {"box": circle_box(c, BASE_R - 2), "mode": "color"}
    ROI_PATH.parent.mkdir(parents=True, exist_ok=True)
    ROI_PATH.write_text(json.dumps({"name": "demo", "teams": {"away": "BLU", "home": "RED"}, "regions": regions}, indent=2), encoding="utf-8")


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def main():
    OUT.mkdir(exist_ok=True)
    timeline = states()
    path = OUT / "demo.webm"
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"VP80"), FPS, (W, H))
    if not vw.isOpened():  # VP8 인코더가 없으면 mp4로 (분석은 되지만 브라우저 재생은 안 될 수 있음)
        path = OUT / "demo.mp4"
        vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    frame = np.zeros((H, W, 3), np.uint8)
    k = 0
    for i in range(int(DURATION * FPS)):
        t = i / FPS
        while k + 1 < len(timeline) and timeline[k + 1][0] <= t:
            k += 1
        draw(frame, timeline[k][1], t)
        vw.write(frame)
    vw.release()

    with (OUT / "demo.srt").open("w", encoding="utf-8") as f:
        for n, (t, _s, text) in enumerate(timeline, 1):
            f.write(f"{n}\n{srt_time(max(t - 0.5, 0))} --> {srt_time(t + 2.5)}\n{text}\n\n")
    write_roi()
    print(f"영상: {path}\n자막: {OUT / 'demo.srt'}\nROI : {ROI_PATH}")


if __name__ == "__main__":
    main()
