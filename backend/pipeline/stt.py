"""
해설 음성 → 텍스트.

우선순위
  1) 영상과 함께 올린 자막 파일(.srt) — 방송 자막이나 직접 받아쓴 대본 (실험 재현성 ↑)
  2) faster-whisper (설치 시) — 영상 파일에서 바로 오디오를 디코딩해 한국어 인식
  3) 없음 — 스코어보드만으로 동작
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Callable, Iterator

log = logging.getLogger(__name__)

Segment = dict  # {"start": float, "end": float, "text": str}

# 음성 인식이 야구 용어를 소리 나는 대로 적는 경우 교정 (실제 중계 테스트에서 발견한 것들)
_FIXES = [
    (re.compile(r"(?<![가-힣])일루"), "1루"),
    (re.compile(r"(?<![가-힣])이루(?![어었])"), "2루"),
    (re.compile(r"(?<![가-힣])삼루"), "3루"),
    (re.compile(r"바운트|번틀"), "번트"),
    (re.compile(r"(?<![가-힣])포볼"), "볼넷"),
    (re.compile(r"볼렛"), "볼넷"),  # 캐시 재생 실험에서 발견 (같은 영상도 실행마다 받아쓰기가 달라짐)
    # '삼진'을 '선진'으로 받아쓰는 경우가 개발 구간 2곳·여러 실행에서 반복 (중계 해설에서 '선진'은 거의 안 쓰임)
    (re.compile(r"선진|3진"), "삼진"),
    # 수비 위치 이름은 '공이 인플레이됨'의 반대 근거로 쓰므로 흔한 오인식을 교정 (4차 시험 표본 2)
    (re.compile(r"유경수"), "유격수"),
    (re.compile(r"태급"), "태그업"),  # 6차 시험 "힐리어드는 태급(태그업), 3루까지"
    # '우익수' 오인식 — KS 2차전 '오익수', KS 1차전 '위익숙', PO 1차전 '오익스'
    (re.compile(r"(?<![가-힣])(오익스|오익수|위익숙|위익수)"), "우익수"),
]


# 야구 용어 인식률을 높이기 위한 힌트 (RULECASTER_WHISPER_PROMPT로 실험 가능)
DEFAULT_PROMPT = "야구 중계. 1루, 2루, 3루, 스트라이크, 볼넷, 번트, 낫아웃, 인필드플라이, 보크, 태그업, 희생플라이, 폭투, 포스아웃, 피치클락, ABS."
PROMPT = os.getenv("RULECASTER_WHISPER_PROMPT", DEFAULT_PROMPT)


def cache_tag(model_name: str) -> str:
    """음성 인식 캐시 구분값: 모델 + (기본값이 아니면) 힌트 문장"""
    return model_name if PROMPT == DEFAULT_PROMPT else f"{model_name}|{PROMPT}"


def normalize(text: str) -> str:
    for pat, rep in _FIXES:
        text = pat.sub(rep, text)
    return text


# 음성 인식이 말을 지어낸 것 거르기 (실시간 받아쓰기용)
# Whisper는 조용하거나 소리가 뭉개지면 유튜브 자막에서 배운 인사말을 지어내거나 같은 말을 되풀이함
_MADE_UP = re.compile(r"시청해\s*주셔서|구독(과|하고|\s*부탁)|좋아요(와|\s*부탁)|알림\s*설정|다음\s*(영상|시간)에\s*(서|만나)|"
                      r"자막\s*(제공|제작|by)|MBC\s*뉴스|KBS\s*뉴스|SBS\s*뉴스|끝까지\s*(봐|시청)|감사합니다\.?\s*$")
_REPEAT_WORDS = re.compile(r"((?:\S+\s+){0,5}?\S+?)([,.!?]?)(?:\s+\1\2?){2,}(?=\s|$)")  # 1~6어절이 3번 이상 이어짐 ("2, 2, 2," 포함)
_REPEAT_CHARS = re.compile(r"(\S{1,4}?)\1{3,}")  # 띄어쓰기 없이 같은 글자 묶음이 4번 이상 (하하하하, 음음음음)


def clean(text: str) -> str:
    """지어낸 말이면 ""(버림), 되풀이는 한 번만 남김"""
    text = _REPEAT_WORDS.sub(r"\1\2", text.strip())
    text = _REPEAT_CHARS.sub(r"\1", text)
    body = re.sub(r"[^가-힣A-Za-z0-9]", "", text)
    if not body:
        return ""  # 말줄임표·기호뿐
    if _MADE_UP.search(text) and len(body) <= 20:
        return ""  # 짧은 인사말 한 문장 (해설 중 "감사합니다"가 길게 섞인 문장은 남김)
    if len(body) >= 10 and len(set(body)) / len(body) < 0.25:
        return ""  # 글자 종류가 너무 적음
    return text


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401  # type: ignore

        return True
    except Exception:
        return False


def _decode_audio(video: Path):
    """ffmpeg로 16kHz 모노 PCM을 직접 뽑아 numpy 배열로 (PyAV 버전 충돌 회피).
    ffmpeg는 imageio-ffmpeg 패키지에 들어 있는 실행 파일을 사용."""
    import subprocess

    import imageio_ffmpeg  # type: ignore
    import numpy as np

    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def _load_model(WhisperModel, name: str):
    """GPU(CUDA) 먼저 시도, 안 되면 CPU.
    모델 로드는 성공해도 실제 인식 때 cuBLAS DLL이 없으면 실패하므로 DLL 존재를 먼저 확인."""
    import ctypes
    import sys

    try:
        if sys.platform == "win32":
            for d in (Path(os.getenv("LOCALAPPDATA", "")) / "Programs/Ollama/lib/ollama/cuda_v12",):
                if (d / "cublas64_12.dll").exists():
                    os.add_dll_directory(str(d))
                    os.environ["PATH"] = f"{d}{os.pathsep}{os.environ['PATH']}"
                    ctypes.CDLL(str(d / "cublas64_12.dll"))
                    break
            else:
                ctypes.CDLL("cublas64_12.dll")
        return WhisperModel(name, device="cuda", compute_type="int8_float16")
    except Exception as e:
        log.info("Whisper GPU 사용 불가 → CPU로 실행 (%s)", e)
        return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=8)


def _ts(s: str) -> float:
    h, m, rest = s.strip().replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def parse_srt(text: str) -> list[Segment]:
    segs = []
    for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
        lines = [l for l in block.splitlines() if l.strip()]
        for i, line in enumerate(lines):
            if "-->" in line:
                a, b = line.split("-->")
                body = " ".join(lines[i + 1 :]).strip()
                if body:
                    segs.append({"start": _ts(a), "end": _ts(b), "text": body})
                break
    return segs


def transcribe(video: Path, srt: Path | None, model_name: str, on_segment: Callable[[Segment], None]) -> str:
    """세그먼트가 나올 때마다 on_segment 호출. 사용한 소스 이름을 반환."""
    if srt and srt.exists():
        for seg in parse_srt(srt.read_text(encoding="utf-8-sig")):
            on_segment(seg)
        return "srt"

    if not whisper_available():
        return "none"

    from faster_whisper import WhisperModel  # type: ignore

    model = _load_model(WhisperModel, model_name)
    segments: Iterator
    segments, _info = model.transcribe(
        _decode_audio(video),
        language="ko",
        vad_filter=True,
        initial_prompt=PROMPT,
    )
    for s in segments:  # 제너레이터 — 인식되는 대로 흘려보냄
        on_segment({"start": float(s.start), "end": float(s.end), "text": s.text.strip()})  # 교정(normalize)은 호출하는 쪽에서
    return "whisper"
