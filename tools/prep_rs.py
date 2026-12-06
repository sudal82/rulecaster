r"""정규시즌 하이라이트 12경기 준비 (렉 적게: tools/gentle.py — 우선순위 최저, CPU 2개)
  backend\.venv\Scripts\python.exe -X utf8 tools\prep_rs.py stt      실시간 조건 받아쓰기(turbo) → eval_cache/rs/<경기>/turbo.json
  backend\.venv\Scripts\python.exe -X utf8 tools\prep_rs.py board    점수판 자동 선택 + 스텝 → eval_cache/rs/<경기>/steps.json
이미 만든 파일은 건너뜀 (중간에 멈춰도 이어서 돌릴 수 있음)"""
import ctypes
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "backend"))
import gentle  # noqa: E402,F401

OUT = ROOT / "eval_cache/rs"
VIDS = sorted((ROOT / "videos").glob("rs*.mp4"))
BROADCAST = {"rs0619_lotte_kiwoom": "mbc", "rs0620_kia_kt": "kbsn", "rs0626_kt_samsung": "spotv", "rs0627_lg_lotte": "kbsn", "rs0702_kt_hanwha": "spotv",
             "rs0705_lotte_kt": "kbsn", "rs0708_kia_lotte": "spotv", "rs0721_ssg_lotte": "spotv", "rs0726_kiwoom_kia": "spotv", "rs0820_kia_hanwha": "spotv",
             "rs0826_lotte_kia": "spotv", "rs0912_kia_kt": "kbsn"}


def stt_all():
    import bench_stt as bs
    from pipeline import stt
    d = Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/lib/ollama/cuda_v12"
    os.add_dll_directory(str(d))
    os.environ["PATH"] = f"{d}{os.pathsep}{os.environ['PATH']}"
    ctypes.CDLL(str(d / "cublas64_12.dll"))
    m = None
    for v in VIDS:
        o = OUT / v.stem / "turbo.json"
        if o.exists():
            continue
        o.parent.mkdir(parents=True, exist_ok=True)
        if m is None:
            m = bs.WhisperModel(str(ROOT / "data_ext/whisper-large-v3-turbo"), device="cuda", compute_type="int8_float16", cpu_threads=2)
        a = stt._decode_audio(v)
        o.write_text(json.dumps(bs.run_chunk(m, a, {}), ensure_ascii=False), encoding="utf-8")
        print("stt", v.stem, flush=True)


def board_all():
    from config import ROI_DIR
    from pipeline import jobs
    from pipeline.scoreboard import load_roi
    for v in VIDS:
        o = OUT / v.stem / "steps.json"
        if o.exists():
            continue
        o.parent.mkdir(parents=True, exist_ok=True)
        score = jobs.pick_roi(v, sorted(p.stem for p in ROI_DIR.glob("*.json")))
        name = BROADCAST.get(v.stem) or max(score, key=score.get)  # 방송사 로고로 확인한 점수판 (자동 선택이 비슷한 모양과 헷갈림)
        got = {"roi": name, "score": score, "steps": [], "k": []}

        class J(jobs.Job):
            def publish(self, msg):
                if msg["type"] == "step":
                    got["steps"].append({x: msg[x] for x in ("t", "since", "state")})
                elif msg["type"] == "kgraphic":
                    got["k"].append(msg["t"])

        if score.get(name, 0) >= 1:
            J(v, None, name, None, cache=True)._run_frames(load_roi(ROI_DIR / f"{name}.json"))
        o.write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
        print("board", v.stem, name, score.get(name), len(got["steps"]), flush=True)


if __name__ == "__main__":
    {"stt": stt_all, "board": board_all}[sys.argv[1]]()
