"""
영상 처리 작업 — 업로드된 영상을 백그라운드에서 분석해 WebSocket 구독자에게 흘려보냅니다.

메시지 종류
  {"type": "meta", "duration": 120.0, "fps": 30, "roi": "demo"}
  {"type": "step", "t": 12.5, "state": {...GameState}}     # 스코어보드 상태가 바뀐 순간만
  {"type": "stt", "start": 11.2, "end": 13.0, "text": "..."}
  {"type": "kgraphic", "t": 95.5, "text": "3K"}              # 탈삼진 그래픽이 처음 보인 시각
  {"type": "progress", "t": 40.0}
  {"type": "source", "stt": "srt" | "whisper" | "none", "ocr": true|false}
  {"type": "done"} / {"type": "error", "message": "..."}
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import uuid
from pathlib import Path

import cv2

from config import CACHE_DIR, MERGE_WINDOW, ROI_DIR, SAMPLE_FPS, STABLE_FRAMES, WHISPER_MODEL
from pipeline import stt as stt_mod
from pipeline.scoreboard import ScoreboardReader, load_roi, ocr_available, state_key

log = logging.getLogger(__name__)


class Job:
    hidden_rate = 0.0  # 점수판이 안 보이는 시간을 합치기 시간으로 셀 비율 (저장 영상 0 — 리플레이를 한 플레이로 봄)

    def __init__(self, video: Path | None, srt: Path | None, roi_name: str, loop: asyncio.AbstractEventLoop, cache: bool = False, stt_sample: int = 0):
        self.id = uuid.uuid4().hex[:10]
        self.stt_sample = stt_sample
        self.video, self.srt, self.roi_name, self.loop, self.cache = video, srt, roi_name, loop, cache
        self.messages: list[dict] = []
        self.subs: set[asyncio.Queue] = set()
        self.done = False

    # ---- pub/sub (이벤트 루프 스레드에서 실행) ----
    def _publish(self, msg: dict):
        self.messages.append(msg)
        for q in list(self.subs):
            q.put_nowait(msg)

    def publish(self, msg: dict):
        self.loop.call_soon_threadsafe(self._publish, msg)

    def subscribe(self) -> tuple[list[dict], asyncio.Queue]:
        q: asyncio.Queue = asyncio.Queue()
        self.subs.add(q)
        return list(self.messages), q

    # ---- 처리 ----
    def start(self):
        t_frames = threading.Thread(target=self._run_auto if self.roi_name == "auto" else self._run_frames, args=() if self.roi_name == "auto" else (load_roi(ROI_DIR / f"{self.roi_name}.json"),), daemon=True)
        t_stt = threading.Thread(target=self._run_stt, daemon=True)
        t_frames.start()
        t_stt.start()

        def waiter():
            t_frames.join()
            t_stt.join()
            self.done = True
            self.publish({"type": "done"})

        threading.Thread(target=waiter, daemon=True).start()

    def _run_auto(self):
        """점수판 모양(위치 설정)을 영상에서 자동으로 고른 뒤 분석"""
        try:
            self.publish({"type": "progress", "t": 0.0})
            score = pick_roi(self.video, sorted(p.stem for p in ROI_DIR.glob("*.json")))
            name, n = max(score.items(), key=lambda kv: kv[1])
        except Exception as e:
            log.exception("roi pick failed")
            self.publish({"type": "error", "message": f"점수판 찾기 실패: {e}"})
            return
        if n < 3:
            self.publish({"type": "error", "message": "아는 점수판 모양이 아니에요. 위치 설정(calibrate.html)을 먼저 만들어 주세요."})
            return
        self.roi_name = name
        self.publish({"type": "roi", "name": name, "score": score})
        self._run_frames(load_roi(ROI_DIR / f"{name}.json"))

    # ---- 평가용 캐시 ----
    def _cache_path(self, kind: str, extra: str) -> Path:
        st = self.video.stat()
        h = hashlib.sha1(f"{self.video.name}|{st.st_size}|{extra}".encode()).hexdigest()[:12]
        return CACHE_DIR / f"{self.video.stem}.{kind}.{h}.json"

    def _frame_readings(self, roi: dict):
        """(t, dt, 스코어보드 상태 또는 None)을 차례로 냄. 캐시가 있으면 영상 대신 캐시에서."""
        src = (Path(__file__).parent / "scoreboard.py").read_bytes()
        extra = hashlib.sha1(src + json.dumps(roi, sort_keys=True).encode() + str(SAMPLE_FPS).encode()).hexdigest()
        path = self._cache_path("frames", extra) if self.cache else None
        if path and path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            self.publish({"type": "meta", "duration": data["duration"], "fps": data["fps"], "roi": self.roi_name, "cached": True})
            self.publish({"type": "source", "ocr": True})
            for t, dt, s, *k in data["readings"]:
                yield t, dt, s, (k[0] if k else None)
            return
        cap = cv2.VideoCapture(str(self.video))
        if not cap.isOpened():
            raise RuntimeError("영상을 열 수 없습니다 (코덱 미지원?)")
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = n / fps if n else None
        self.publish({"type": "meta", "duration": duration, "fps": fps, "roi": self.roi_name})
        self.publish({"type": "source", "ocr": ocr_available()})
        reader = ScoreboardReader(roi)
        every = max(1, round(fps / SAMPLE_FPS))
        idx = 0
        rec = []
        while cap.grab():
            if idx % every == 0:
                ok, frame = cap.retrieve()
                if ok:
                    t, dt, s = idx / fps, every / fps, reader.read(frame)
                    rec.append([t, dt, s, reader.k_text])
                    yield t, dt, s, reader.k_text
            idx += 1
        cap.release()
        if path:
            path.write_text(json.dumps({"duration": duration, "fps": fps, "readings": rec}, ensure_ascii=False), encoding="utf-8")

    def _run_frames(self, roi: dict):
        try:
            idx = 0
            cand_key, cand_t, cand_n, last_key = None, 0.0, 0, None
            # 방송사 그래픽 애니메이션(주자 이동 시 다이아몬드가 잠깐 비는 등)을 거르기 위해 ROI별로 조정 가능
            stable = int(roi.get("stable_frames", STABLE_FRAMES))
            prev_seen_t = 0.0
            # 위치 설정의 팀 이름은 그 설정을 만든 경기의 것이라 다른 경기에서는 틀림 → 자막에 잘못된 팀이 나오지 않게 중립 표시
            def emit(st):
                state = st["state"] if self.roi_name == "demo" else {**st["state"], "teams": {"away": "원정", "home": "홈"}}
                self.publish({"type": "step", **st, "state": state})

            merger = StepMerger(float(roi.get("merge_window", MERGE_WINDOW)), emit)
            next_progress = 0.0

            def progress(t):
                nonlocal next_progress
                if t >= next_progress:
                    # 합치기 대기 중인 스텝보다 앞서 '분석 완료' 시각을 알리면 안 됨 (프론트의 해설 전용 이벤트 판단용)
                    # 스코어보드가 안 보이는 동안(리플레이)에는 다음 스텝이 그 이전 해설까지 가져갈 수 있으므로
                    # '직전 상태가 마지막으로 보인 시각 - 5초' 이상으로 알리지 않음
                    self.publish({"type": "progress", "t": round(max(0.0, min(merger.safe_time(t), prev_seen_t - 5)), 1)})
                    next_progress = t + 2

            last_k_t = -99.0
            for t, dt, s, k_text in self._frame_readings(roi):
                if k_text:
                    if t - last_k_t > 5:  # 같은 그래픽은 처음 보일 때 한 번만
                        self.publish({"type": "kgraphic", "t": round(t, 2), "text": k_text})
                    last_k_t = t
                # 합치기 시간은 '스코어보드가 보이는 시간'만 셈 (리플레이 공백은 한 플레이 안으로 봄)
                merger.tick(dt if s is not None else dt * self.hidden_rate, visible=s is not None or self.hidden_rate > 0)
                if s is None:  # 스코어보드 없는 화면(그래픽·리플레이 등) → 건너뜀
                    cand_key, cand_n = None, 0
                    progress(t)
                    continue
                k = state_key(s)
                if k == last_key:
                    prev_seen_t = t  # 확정된 직전 상태가 마지막으로 화면에 보인 시각
                if k == cand_key:
                    cand_n += 1
                else:
                    cand_key, cand_t, cand_n = k, t, 1
                # 깜빡임·전환 효과로 인한 오인식을 막기 위해 N프레임 연속 같을 때만 확정
                if cand_n == stable and k != last_key:
                    last_key = k
                    # since: 리플레이 등으로 스코어보드가 사라졌다 돌아온 경우, 실제 플레이는 since 무렵에 일어남
                    merger.add(round(cand_t, 2), s, since=round(prev_seen_t, 2))
                    prev_seen_t = t
                progress(t)
            merger.flush()
        except Exception as e:
            log.exception("frame processing failed")
            self.publish({"type": "error", "message": f"영상 분석 실패: {e}"})

    def _run_stt(self):
        try:
            # stt_sample > 0: 같은 설정으로 받아쓰기를 새로 한 번 더 (Whisper 결과가 실행마다 달라지는 것에 대한 강건성 확인용)
            tag = stt_mod.cache_tag(WHISPER_MODEL) + (f"|sample{self.stt_sample}" if self.stt_sample else "")
            path = self._cache_path("stt", tag) if self.cache and not self.srt else None
            if path and path.exists():
                # 원문(교정 전)을 저장해 두므로 교정 규칙(normalize)을 바꾸면 바로 반영됨
                for seg in json.loads(path.read_text(encoding="utf-8")):
                    self.publish({"type": "stt", **seg, "text": stt_mod.normalize(seg["text"])})
                self.publish({"type": "source", "stt": "whisper(cache)"})
                return
            raw = []

            def on_seg(seg):
                raw.append(seg)
                self.publish({"type": "stt", **seg, "text": stt_mod.normalize(seg["text"])})

            src = stt_mod.transcribe(self.video, self.srt, WHISPER_MODEL, on_seg)
            if path and src == "whisper":
                path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            self.publish({"type": "source", "stt": src})
        except Exception as e:
            log.exception("stt failed")
            self.publish({"type": "source", "stt": "none"})
            self.publish({"type": "error", "message": f"음성 인식 실패: {e}"})


class StepMerger:
    """짧은 시간 안에 연달아 바뀐 스코어보드 상태를 하나의 스텝으로 합침.

    방송 그래픽은 한 플레이의 결과를 여러 칸에 1~2초 차이로 따로 반영한다
    (예: 희생번트 → 아웃 수가 먼저 바뀌고, 주자 위치가 1~2초 뒤에 바뀜).
    그대로 두면 '아웃 +1'과 '주자 진루'가 서로 다른 스텝으로 쪼개져 규칙 감지가 실패하므로,
    마지막 변화 후 window초 동안 추가 변화가 없을 때 최종 상태 하나만 내보낸다.
    중간에 원래 상태로 되돌아오면(그래픽 깜빡임) 아무것도 내보내지 않는다.

    window는 '스코어보드가 보이는 시간'만 센다 (held-out 평가 반영):
    몸에 맞는 공 → 그래픽이 주자만 먼저 옮김 → 리플레이 20초 → 타자 1루 표시 처럼
    한 플레이의 결과가 리플레이를 사이에 두고 나뉘어 나오는 경우를 하나로 묶기 위함.
    """

    def __init__(self, window: float, emit):
        self.window, self.emit = window, emit
        self.pending = None  # {"t": 첫 변화 시각, "state": 최신 상태, "since": ...}
        self.visible_since_change = 0.0  # 마지막 변화 확정 이후 스코어보드가 보인 누적 시간
        self.emitted_key = None
        self.emitted_state = None

    @staticmethod
    def _is_result(a: dict | None, b: dict) -> bool:
        """아웃·주자·점수·이닝 중 하나라도 바뀜 = '플레이 결과' 변화 (카운트만 바뀐 건 투구)"""
        return a is None or any(a[k] != b[k] for k in ("inning", "half", "outs", "bases", "score"))

    def _should_merge(self, new: dict) -> bool:
        """시간이 아니라 야구 구조로 플레이 경계를 정함 (2차 시험에서 시간 기준 합치기가 볼넷 4개를 놓침):
          - 카운트만 바뀐 변화(투구)는 절대 합치지 않음 → 결과 직전의 카운트(예: 3볼)가 보존됨
          - 결과 변화끼리만 합침 (그래픽이 주자·타자를 리플레이 사이에 따로 갱신하는 경우)
          - 단, 앞 결과에서 카운트가 0-0(타석 종료)이고 새 상태에 카운트가 다시 생겼으면 다음 타자 → 별개
        """
        if not self.pending or self.visible_since_change > self.window or self.emitted_state is None:
            return False  # 첫 상태(기준점)는 항상 단독 스텝
        p = self.pending["state"]
        if not self._is_result(self.emitted_state, p) or not self._is_result(p, new):
            return False
        pa_ended = p["balls"] == 0 and p["strikes"] == 0 and (new["balls"] or new["strikes"])
        return not pa_ended

    def add(self, t: float, state: dict, since: float | None = None):
        if self._should_merge(state):
            self.pending.update(state=state)  # 첫 변화 시각·since는 유지
        else:
            self.flush()
            self.pending = {"t": t, "state": state, "since": since if since is not None else t}
        self.visible_since_change = 0.0

    def tick(self, dt: float, visible: bool = True):
        if not self.pending:
            return
        if visible:
            self.visible_since_change += dt
        if self.visible_since_change > self.window:
            self.flush()

    def flush(self):
        if not self.pending:
            return
        key = state_key(self.pending["state"])
        if key != self.emitted_key:
            self.emitted_key = key
            self.emitted_state = self.pending["state"]
            self.emit({"t": self.pending["t"], "since": self.pending["since"], "state": self.pending["state"]})
        self.pending = None

    def safe_time(self, now: float) -> float:
        return min(now, self.pending["t"] - 0.01) if self.pending else now


def pick_roi(video: Path, names: list[str]) -> dict[str, int]:
    """여러 위치 설정 중 이 영상에 맞는 것 고르기: 0.5초 간격 두 장면에서 같은 상태가 읽힌 횟수.
    스코어보드 유무를 확인하는 설정만 대상 (demo처럼 아무 화면이나 읽는 설정은 제외)."""
    cap = cv2.VideoCapture(str(video))
    dur = (cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) / (cap.get(cv2.CAP_PROP_FPS) or 30)
    readers = {}
    for n in names:
        roi = load_roi(ROI_DIR / f"{n}.json")
        if "count" in roi["regions"] or "half_arrow" in roi["regions"] or "presence" in roi:
            readers[n] = ScoreboardReader(roi, ocr_every=1)
    score = {n: 0 for n in readers}
    order = sorted(range(40), key=lambda i: (i % 5, i))  # 영상 전체를 듬성듬성 먼저 훑음
    for n_done, i in enumerate(order):
        top = sorted(score.values(), reverse=True) + [0, 0]
        # 충분히 앞서면 일찍 끝냄 (같은 모양을 읽는 쌍둥이 설정이 있을 수 있어 24번 보면 동점이라도 끝냄)
        if top[0] >= 5 and (top[1] * 3 <= top[0] or n_done >= 24):
            break
        t = dur * (i + 0.5) / 40
        pair = []
        for dt in (0.0, 0.5):
            cap.set(cv2.CAP_PROP_POS_MSEC, (t + dt) * 1000)
            ok, f = cap.read()
            if ok:
                pair.append(f)
        if len(pair) < 2:
            continue
        for n, r in readers.items():
            a, b = r.read(pair[0]), r.read(pair[1])
            if a and b and state_key(a) == state_key(b):
                score[n] += 1
    cap.release()
    return score


def grab_frames(video: Path, times: list[float], width: int = 768) -> list[bytes]:
    """VLM에 보낼 키프레임 추출 (JPEG)."""
    cap = cv2.VideoCapture(str(video))
    out = []
    for t in times:
        cap.set(cv2.CAP_PROP_POS_MSEC, max(t, 0) * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        h, w = frame.shape[:2]
        if w > width:
            frame = cv2.resize(frame, (width, int(h * width / w)))
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            out.append(buf.tobytes())
    cap.release()
    return out
