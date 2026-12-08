"""
실시간 입력 — 브라우저가 화면 공유로 받은 중계 화면(JPEG, 초당 2장)과 소리(16kHz PCM)를 보내면
저장 영상과 같은 방식으로 점수판을 읽고 해설을 받아써 이벤트를 흘려보냄.

브라우저 → 서버 (바이너리): [종류 1바이트][시각 float64 LE][내용]   종류 0 = JPEG, 1 = PCM int16 모노 16kHz
서버 → 브라우저: jobs.py와 같은 JSON 메시지 (step / stt / kgraphic / roi / progress / error)
"""
from __future__ import annotations

import logging
import queue
import re
import struct
import threading

import cv2
import numpy as np

from config import LIVE_WHISPER, ROI_DIR, SAMPLE_FPS, WHISPER_MODEL
from pipeline import stt as stt_mod
from pipeline.jobs import Job
from pipeline.scoreboard import ScoreboardReader, load_roi, ocr_available, state_key

log = logging.getLogger(__name__)
RATE = 16000
_whisper = None
_whisper_lock = threading.Lock()


def _model():
    global _whisper
    with _whisper_lock:
        if _whisper is None:
            from faster_whisper import WhisperModel  # type: ignore

            _whisper = stt_mod._load_model(WhisperModel, LIVE_WHISPER)
            _whisper.rc_name = "turbo" if "turbo" in LIVE_WHISPER else LIVE_WHISPER
            if _whisper.model.device != "cuda" and "turbo" in LIVE_WHISPER:  # CPU로는 실시간이 안 됨
                _whisper = stt_mod._load_model(WhisperModel, WHISPER_MODEL)
                _whisper.rc_name = WHISPER_MODEL
    return _whisper


def _light_ocr():
    """실시간에서는 OCR이 CPU를 2개만 쓰게 (기본은 모든 코어를 써서 PC가 버벅임)"""
    from pipeline import scoreboard as sb

    if getattr(sb, "_light", False):
        return
    try:
        from rapidocr import RapidOCR  # type: ignore

        sb._ocr = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": 2, "EngineConfig.onnxruntime.inter_op_num_threads": 1})
        sb._ocr_checked = True
        sb._light = True
    except Exception as e:
        log.info("가벼운 OCR 설정 실패, 기본값 사용: %s", e)


_line_ocr = None
HR_BAND = (0.15, 0.925, 0.40, 0.075)  # 하단 점수바 자리 (tving 모양)


def hr_text(frame, hidden=True):
    """점수바 자리에 흐르는 'HOME RUN' 그래픽이 보이면 그 글자, 아니면 "" (선명한 색 띠, 또는 점수판이 가려진 동안의 검은 띠가 아니면 None — OCR도 하지 않음)"""
    from pipeline import scoreboard as sb

    crop = sb._crop(frame, HR_BAND)
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    vivid = (hsv[..., 1] > 110) & (hsv[..., 2] > 70)
    dark = hsv[..., 2] < 60  # KT처럼 검은 띠
    white = (hsv[..., 1] < 60) & (hsv[..., 2] > 200)
    if not (vivid.mean() >= 0.45 or hidden and dark.mean() >= 0.4) or not 0.02 < white.mean() < 0.5:
        return None
    # 한 줄 글자라 위치 찾기 없이 인식만 (1.1초 → 0.03초). use_det는 객체에 남으므로 점수판용 OCR과 따로 둠
    global _line_ocr
    if _line_ocr is None:
        from rapidocr import RapidOCR  # type: ignore

        _line_ocr = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": 2, "EngineConfig.onnxruntime.inter_op_num_threads": 1})
    text = "".join(_line_ocr(crop, use_det=False, use_cls=False).txts or []).upper().replace(" ", "")
    return text if re.search(r"HOME|ERUN|RUNHO", text) else ""


class LiveJob(Job):
    """Job과 같은 처리 순서(안정 확인 → 합치기 → 발행)를 쓰되, 프레임·소리를 파일 대신 큐에서 받음"""

    hidden_rate = 0.5  # 실시간에서는 리플레이가 길어도 8초 안에는 설명이 나오게

    def __init__(self, roi_name: str, loop):
        super().__init__(None, None, roi_name, loop)
        self.frames: queue.Queue = queue.Queue(maxsize=8)
        self.pcm: queue.Queue = queue.Queue()
        self.dropped = 0
        self.closed = False

    def start(self):
        if self.roi_name == "none":  # 해설만 듣기
            threading.Thread(target=self._drop_frames, daemon=True).start()
            threading.Thread(target=self._run_stt, daemon=True).start()
            return
        _light_ocr()
        threading.Thread(target=self._run_auto if self.roi_name == "auto" else lambda: self._run_frames(load_roi(ROI_DIR / f"{self.roi_name}.json")), daemon=True).start()
        threading.Thread(target=self._run_stt, daemon=True).start()

    def feed(self, data: bytes):
        kind, t = data[0], struct.unpack("<d", data[1:9])[0]
        if kind == 0:
            if self.frames.full():  # 분석이 밀리면 오래된 장면을 버림 (실시간 유지)
                try:
                    self.frames.get_nowait()
                    self.dropped += 1
                except queue.Empty:
                    pass
            self.frames.put((t, data[9:]))
        else:
            self.pcm.put((t, np.frombuffer(data[9:], np.int16)))

    def close(self):
        self.closed = True
        self.frames.put(None)
        self.pcm.put(None)

    def _drop_frames(self):
        while self.frames.get() is not None:
            pass

    def _next_frame(self):
        while True:
            item = self.frames.get()
            if item is None:
                return None
            img = cv2.imdecode(np.frombuffer(item[1], np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                return item[0], img

    def _run_auto(self):
        """점수판 모양 찾기: 연속한 두 장면에서 같은 상태가 읽히는 설정을 고름. 찾을 때까지 계속 봄"""
        readers = {}
        for p in sorted(ROI_DIR.glob("*.json")):
            roi = load_roi(p)
            if "count" in roi["regions"] or "half_arrow" in roi["regions"] or "presence" in roi:
                readers[p.stem] = ScoreboardReader(roi, ocr_every=1)
        score, last = {n: 0 for n in readers}, {}
        self.publish({"type": "source", "ocr": ocr_available()})
        seen = 0
        while True:
            item = self._next_frame()
            if item is None:
                return
            seen += 1
            for n, r in readers.items():
                s = r.read(item[1])
                k = state_key(s) if s else None
                if k is not None and last.get(n) == k:
                    score[n] += 1
                last[n] = k
            top = sorted(score.values(), reverse=True) + [0, 0]
            if top[0] >= 4 and (top[1] * 3 <= top[0] or top[0] >= 12):
                break
            if seen % 40 == 0:
                self.publish({"type": "searching", "seen": seen, "score": score})
        self.roi_name = max(score, key=score.get)
        self.publish({"type": "roi", "name": self.roi_name, "score": score})
        self._run_frames(load_roi(ROI_DIR / f"{self.roi_name}.json"))

    def _frame_readings(self, roi: dict):
        reader = ScoreboardReader(roi)
        prev_t, hr_t, hr_check = None, -99.0, -99.0
        while True:
            item = self._next_frame()
            if item is None:
                return
            t, img = item
            dt = min(2.0, t - prev_t) if prev_t is not None else 1 / SAMPLE_FPS
            prev_t = t
            s = reader.read(img)
            # 'HOME RUN' 그래픽 확인 (하단 점수바 모양, 1초에 한 번). 흐르는 글자가 점수판으로 잘못 읽힐 수 있어 s와 무관하게 봄
            if self.roi_name == "tving" and t - hr_check >= 0.9:
                hr_check = t
                try:
                    seen = hr_text(img, s is None)
                except Exception as e:  # OCR이 없어도 나머지는 그대로
                    seen, hr_check = "", 1e9
                    log.info("HOME RUN 그래픽 확인 끔: %s", e)
                if seen and t - hr_t > 30:
                    hr_t = t
                    self.publish({"type": "hrgraphic", "t": round(t, 2)})
            yield t, dt, s, reader.k_text

    def _run_stt(self):
        """4초 이상 모이고 잠깐 조용해지면(또는 8초가 되면) 받아쓰기. 밀려 있으면 20초까지 한꺼번에 (Whisper는 길이와 상관없이 30초 단위로 계산)
        실시간용 설정: 온도 재시도·힌트 문장 없음 — 힌트를 주면 짧은 조각에서 "1루, 2루, 3루…"를 반복하며 수십 초 걸렸음"""
        if not stt_mod.whisper_available():
            self.publish({"type": "source", "stt": "none"})
            return
        try:
            model = _model()
            self.publish({"type": "source", "stt": "whisper(live)", "model": getattr(model, "rc_name", "")})
            buf, t0, n = [], 0.0, 0
            while True:
                item = self.pcm.get()
                if item is not None:
                    if not buf:
                        t0 = item[0]
                    buf.append(item[1])
                    n += len(item[1])
                    tail = np.concatenate(buf[-2:]).astype(np.float32) / 32768.0 if buf else np.zeros(1)
                    quiet = float(np.sqrt((tail[-RATE // 3:] ** 2).mean())) < 0.02
                    if not (n >= 8 * RATE or (n >= 4 * RATE and quiet)) or (self.pcm.qsize() and n < 20 * RATE):
                        continue
                if n >= RATE:
                    audio = np.concatenate(buf).astype(np.float32) / 32768.0
                    segs, _ = model.transcribe(audio, language="ko", vad_filter=True, beam_size=5, temperature=0.0, condition_on_previous_text=False, log_prob_threshold=None, no_speech_threshold=None)
                    for s in segs:
                        text = stt_mod.clean(stt_mod.normalize(s.text.strip()))
                        if text:
                            self.publish({"type": "stt", "start": t0 + float(s.start), "end": t0 + float(s.end), "text": text})
                if buf:
                    self.publish({"type": "stt_t", "t": t0 + n / RATE})  # 이 시각까지는 해설을 다 받아씀
                buf, n = [], 0
                if item is None:
                    return
        except Exception as e:
            log.exception("live stt failed")
            self.publish({"type": "error", "message": f"음성 인식 실패: {e}"})
