"""
스코어보드 인식 — 중계 화면 구석의 스코어버그에서 GameState를 읽어냅니다.

방송사마다 스코어보드 위치/모양이 다르므로 ROI 설정(JSON)을 따로 둡니다.
  - 불 들어오는 요소(B/S/O 점, 주자 다이아몬드, 초/말 화살표): 픽셀 밝기·채도로 판별 → OCR 불필요, 빠르고 정확
  - 숫자(점수, 이닝): OCR (rapidocr 설치 시). 없으면 이전 값 유지

ROI 형식 (좌표는 화면 대비 0~1 비율):
{
  "name": "demo",
  "teams": {"away": "BLU", "home": "RED"},
  "regions": {
    "ball1": {"box": [x, y, w, h], "mode": "color"},     # 색이 있는 불빛
    "half_top": {"box": [...], "mode": "bright"},         # 흰색 불빛
    "away_score": {"box": [...], "mode": "digits"},       # 숫자 OCR
    ...
  }
}
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)

LIT_KEYS = ["ball1", "ball2", "ball3", "strike1", "strike2", "out1", "out2", "base1", "base2", "base3", "half_top", "half_bottom"]
DIGIT_KEYS = ["away_score", "home_score", "inning"]

# ---------- 선택 의존성: OCR ----------
_ocr = None
_ocr_checked = False


def ocr_available() -> bool:
    global _ocr, _ocr_checked
    if not _ocr_checked:
        _ocr_checked = True
        for mod in ("rapidocr_onnxruntime", "rapidocr"):  # 구버전 / 신버전 패키지 모두 지원
            try:
                _ocr = __import__(mod, fromlist=["RapidOCR"]).RapidOCR()
                break
            except Exception as e:  # 설치 안 됨 / 로드 실패
                log.info("OCR 패키지 %s 사용 불가: %s", mod, e)
        if _ocr is None:
            log.info("OCR 비활성화 — 점수·이닝 숫자는 읽지 않습니다")
    return _ocr is not None


def _ocr_text(img: np.ndarray) -> str:
    if not ocr_available() or img.size == 0:
        return ""
    # 작은 글자는 키우고 여백을 줘서 인식률 개선
    h = img.shape[0]
    if h < 48:
        scale = 48 / max(h, 1)
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    img = cv2.copyMakeBorder(img, 12, 12, 12, 12, cv2.BORDER_REPLICATE)
    out = _ocr(img)
    if isinstance(out, tuple):  # rapidocr_onnxruntime: ([[box, text, score], ...], elapse)
        return "".join(r[1] for r in (out[0] or []))
    return "".join(getattr(out, "txts", None) or [])  # rapidocr (신버전)


def _k_band(frame: np.ndarray, kb: dict) -> bool:
    def hsv(box):
        return cv2.cvtColor(_crop(frame, box), cv2.COLOR_BGR2HSV)

    def yellow(h):
        return ((h[..., 0] >= 15) & (h[..., 0] <= 40) & (h[..., 1] > 90) & (h[..., 2] > 150)).mean()
    band, k = hsv(kb["band"]), hsv(kb["k"])
    return yellow(band) > 0.45 and (k[..., 2] < 80).mean() > 0.45 and yellow(k) > 0.15

class _OcrMemo:
    """같은 자리의 잘라낸 이미지가 직전과 거의 같으면 OCR을 다시 하지 않고 직전 결과를 씀.
    OCR 1회 약 0.14초 × 매 프레임 카운트 판독이 분석 시간의 대부분이었음 (5분 영상 OCR 930회, 140초)."""

    def __init__(self, tol: float = 3.0):
        self.tol, self.last = tol, {}

    def get(self, key: str, img: np.ndarray, fn):
        if img.size == 0:
            return fn(img)
        small = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (48, 16), interpolation=cv2.INTER_AREA).astype(np.int16)
        prev = self.last.get(key)
        if prev is not None and prev[0].shape == small.shape and float(np.abs(prev[0] - small).mean()) < self.tol:
            return prev[1]
        val = fn(img)
        self.last[key] = (small, val)
        return val


class _MonoDigits:
    """OCR이 못 읽는 숫자 보완 — 이닝·점수는 경기 중 줄어들지 않는다는 점을 이용.
    (6차 시험: 5차전 그래픽 글꼴의 '4'를 RapidOCR이 어떤 전처리로도 못 읽어 4회를 계속 3회로 판독 → 공수교대·병살 놓침)
    - OCR이 읽은 값마다 잘라낸 이미지(축소 흑백)를 기억
    - OCR이 실패하면 기억한 이미지 중 가장 비슷한 값을 사용
    - 어느 것과도 다른 새 모양이 두 번 연속 보이면 '지금까지 최대값 + 1'로 판단 (그래픽이 나타나는 중간 화면 등 한 번짜리 잡음은 무시)"""

    def __init__(self, tol: float = 15.0):
        self.tol, self.refs, self.pending = tol, {}, {}

    @staticmethod
    def _small(img: np.ndarray) -> np.ndarray:
        return cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (24, 16), interpolation=cv2.INTER_AREA).astype(np.int16)

    def fix(self, key: str, img: np.ndarray, val: int | None) -> int | None:
        if img.size == 0:
            return val
        small = self._small(img)
        refs = self.refs.setdefault(key, {})
        if val is not None:
            refs[val] = small
            self.pending.pop(key, None)
            return val
        if not refs:
            return None
        dist = lambda a: float(np.abs(a - small).mean())  # noqa: E731
        best_val, best_img = min(refs.items(), key=lambda kv: dist(kv[1]))
        if dist(best_img) < self.tol:
            return best_val
        prev = self.pending.get(key)
        if prev is not None and float(np.abs(prev - small).mean()) < self.tol:
            new = max(refs) + 1
            refs[new] = small
            del self.pending[key]
            return new
        self.pending[key] = small
        return None


def _read_digits(img: np.ndarray) -> int | None:
    m = re.search(r"\d+", _ocr_text(img))
    return int(m.group()) if m else None


_rec_ocr = None


def _read_digits_rec(img: np.ndarray) -> int | None:
    """작은 숫자 한 줄: 글자 위치 찾기 없이 인식만 (SBS 이닝 숫자에서 찾기가 자주 실패해 빈 값이 나왔음, 반복학습 8회).
    use_det는 객체에 남으므로 점수판용 OCR과 따로 둠"""
    global _rec_ocr
    if not ocr_available() or img.size == 0:
        return None
    if _rec_ocr is None:
        _rec_ocr = type(_ocr)(params={"EngineConfig.onnxruntime.intra_op_num_threads": 2, "EngineConfig.onnxruntime.inter_op_num_threads": 1})
    img = cv2.copyMakeBorder(cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), 8, 8, 8, 8, cv2.BORDER_REPLICATE)
    m = re.search(r"\d+", "".join(getattr(_rec_ocr(img, use_det=False, use_cls=False), "txts", None) or []))
    return int(m.group()) if m else None


def _read_count(img: np.ndarray) -> tuple[int, int] | None:
    """'2-1' 같은 볼-스트라이크 숫자 표기 읽기. 형식이 안 맞으면 None (스코어보드 없는 화면으로 간주)."""
    text = _ocr_text(img)
    # 'digit-digit' 형태를 우선 (그래픽 테두리가 글자로 읽혀 '0-2-2'처럼 나오는 경우가 있었음)
    m = re.search(r"(\d)\s*[-–—~]\s*(\d)", text)
    if m:
        b, s = int(m.group(1)), int(m.group(2))
    else:
        digits = re.findall(r"\d", text)
        if len(digits) != 2:
            return None
        b, s = int(digits[0]), int(digits[1])
    return (b, s) if b <= 3 and s <= 2 else None


def _arrow_half(img: np.ndarray, color: str = "red") -> str | None:
    """▲/▼ 한 칸짜리 화살표: 색 있는 픽셀이 아래쪽에 몰려 있으면 ▲(초), 위쪽이면 ▼(말).
    color: "red" (4차전 그래픽, 빨간 화살표) / "dark" (5차전 그래픽, 흰 바탕의 검은 화살표)"""
    if img.size == 0:
        return None
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    if color == "white":  # MBC 하단 바: 검은 바탕의 흰 화살표
        mask = (hsv[..., 2] > 170) & (hsv[..., 1] < 60)
        if mask.mean() > 0.6:
            return None
    elif color == "dark":
        mask = (hsv[..., 2] < 90)
        if mask.mean() > 0.6:  # 바탕까지 어두움 = 흰 스코어보드가 아닌 화면
            return None
    else:
        hue = hsv[..., 0]
        red = (hue < 10) | (hue > 170)  # ▲▼는 빨간색 — 같은 자리에 뜨는 '2K' 등 다른 색 그래픽을 화살표로 오인하지 않게
        mask = red & (hsv[..., 1] > 90) & (hsv[..., 2] > 100)
    if mask.mean() < 0.05:
        return None
    h = mask.shape[0] // 2
    return "top" if mask[h:].sum() > mask[:h].sum() else "bottom"


# ---------- ROI ----------
def load_roi(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _crop(frame: np.ndarray, box) -> np.ndarray:
    H, W = frame.shape[:2]
    x, y, w, h = box
    x0, y0 = max(int(x * W), 0), max(int(y * H), 0)
    x1, y1 = min(int((x + w) * W), W), min(int((y + h) * H), H)
    return frame[y0:y1, x0:x1]


def _is_lit(img: np.ndarray, mode: str, cfg: dict) -> bool:
    if img.size == 0:
        return False
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    s, v = hsv[..., 1], hsv[..., 2]
    if mode == "bright":
        mask = v > cfg.get("min_v", 170)
    else:  # color
        mask = (v > cfg.get("min_v", 120)) & (s > cfg.get("min_s", 90))
    return float(mask.mean()) > cfg.get("ratio", 0.25)


class ScoreboardReader:
    """프레임 → GameState. 숫자 OCR은 비싸므로 매 프레임이 아니라 일정 간격으로만 수행."""

    def __init__(self, roi: dict, ocr_every: int = 4):
        self.roi = roi
        self.ocr_every = ocr_every
        self._n = 0
        self._digits = {"away_score": 0, "home_score": 0, "inning": 1}
        self._memo = _OcrMemo(float(roi.get("ocr_memo_tol", 3.0)))  # 0이면 끔
        self._mono = _MonoDigits() if roi.get("mono_digits", True) else None

    def read(self, frame: np.ndarray) -> dict | None:
        """GameState를 반환. 스코어보드가 없는 화면(그래픽·리플레이 등)이면 None."""
        regions = self.roi["regions"]
        self.k_text = None  # 탈삼진 그래픽('3K')이 보이면 그 글자 — 상태와 따로 알림 (1회 반복 학습 R2)
        # SBS: 점수판 아래 줄이 '검은 칸의 노란 K + 노란 STRIKEOUT 띠'로 바뀜 → 색으로 확인 (반복학습 8회)
        kb = self.roi.get("k_band")
        if kb and _k_band(frame, kb):
            self.k_text = "K"

        # 카운트 숫자도 화살표 색도 없는 그래픽(SBS)용: 바탕색이 맞을 때만 스코어보드로 봄 (ROI에 presence가 있을 때만 동작)
        for p in self.roi.get("presence", []):
            hsv = cv2.cvtColor(_crop(frame, p["box"]), cv2.COLOR_BGR2HSV)
            if cv2.inRange(hsv, np.array(p["hsv_min"]), np.array(p["hsv_max"])).mean() < 255 * p.get("ratio", 0.9):
                return None

        # 카운트가 숫자로 표시되는 방송(예: TVING): 매 프레임 OCR, 못 읽으면 스코어보드 없는 화면
        count = None
        if "count" in regions:
            count = self._memo.get("count", _crop(frame, regions["count"]["box"]), _read_count)
            if count is None:
                return None
        arrow = (_arrow_half(_crop(frame, regions["half_arrow"]["box"]), regions["half_arrow"].get("color", "red"))
                 if "half_arrow" in regions else None)
        if "half_arrow" in regions:
            if arrow is not None:
                self._last_arrow = arrow
            elif count is not None and getattr(self, "_last_arrow", None):
                # 탈삼진('3K')·'2K' 그래픽이 화살표 자리만 덮는 경우 (3차 시험에서 삼진을 놓친 원인):
                # 카운트는 읽혔으므로 스코어보드는 보이는 화면 → 초/말은 직전 값 유지
                arrow = self._last_arrow
                if "k_graphic" in self.roi:
                    m = re.search(r"\d{1,2}K", _ocr_text(_crop(frame, self.roi["k_graphic"])))
                    self.k_text = m.group() if m else None
            else:
                return None

        lit = {}
        for key in LIT_KEYS:
            r = regions.get(key)
            lit[key] = bool(r) and _is_lit(_crop(frame, r["box"]), r.get("mode", "color"), r)
        # 볼·스트라이크·아웃·주자 칸이 모두 켜짐 = 점수판이 아니라 밝은 화면(리플레이·이닝 그래픽) (반복학습 10회)
        cells = [k for k in LIT_KEYS[:10] if k in regions]
        if len(cells) >= 8 and all(lit[k] for k in cells):
            return None

        # 숫자 OCR은 비싸므로: 불빛 패턴이 바뀐 순간(득점·이닝 변화가 같이 일어날 가능성 큼) + 주기적으로만
        pattern = (tuple(lit.values()), count, arrow)
        changed = pattern != getattr(self, "_last_pattern", None)
        self._last_pattern = pattern
        if changed or self._n % self.ocr_every == 0:
            for key in DIGIT_KEYS:
                r = regions.get(key)
                if r:
                    crop = _crop(frame, r["box"])
                    val = self._memo.get(key, crop, _read_digits_rec if self.roi.get("digit_ocr") == "rec" else _read_digits)
                    if self._mono:
                        val = self._mono.fix(key, crop, val)
                    if val is not None:
                        self._digits[key] = val
        self._n += 1

        half = arrow or ("bottom" if lit["half_bottom"] and not lit["half_top"] else "top")
        balls, strikes = count if count else (
            sum(lit[k] for k in ("ball1", "ball2", "ball3")),
            sum(lit[k] for k in ("strike1", "strike2")),
        )
        return {
            "inning": self._digits["inning"],
            "half": half,
            "balls": balls,
            "strikes": strikes,
            "outs": sum(lit[k] for k in ("out1", "out2")),
            "bases": [lit["base1"], lit["base2"], lit["base3"]],
            "score": {"away": self._digits["away_score"], "home": self._digits["home_score"]},
            "teams": self.roi.get("teams", {"away": "AWAY", "home": "HOME"}),
        }


def state_key(s: dict) -> tuple:
    return (s["inning"], s["half"], s["balls"], s["strikes"], s["outs"], tuple(s["bases"]), s["score"]["away"], s["score"]["home"])
