r"""
받아쓰기 힌트 시험: Whisper에 용어 사전 이름을 힌트로 주면 용어를 더 잘 받아쓰나
  - 새 경기 10~14차 소리를 실시간과 같은 조건(8초 조각, bench_stt.run_chunk)으로 받아씀
  - 방식: hot (hotwords로 용어 이름) · prompt (initial_prompt로 용어 이름)
  - 힌트 없음은 이미 있는 eval_cache/test1X/turbo.json을 그대로 씀

  backend\.venv\Scripts\python.exe -X utf8 tools\stt_hint.py run [hot prompt]
  python -X utf8 tools\stt_hint.py compare      → docs/설계/받아쓰기_힌트_비교.md
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
GAMES = {"test10": "spo1_5to10min", "test11": "spo3_5to15min", "test12": "po3_5to15min", "test13": "po4_5to15min", "test14": "po5_5to15min"}
TERMS = json.loads((ROOT / "data/terms.json").read_text(encoding="utf-8"))["terms"]


def hint_words():
    """용어 이름 (괄호 설명 빼고, '·'로 묶인 건 나눔)"""
    out = []
    for t in TERMS:
        for w in re.sub(r"\(.*?\)", "", t["term"]).split("·"):
            w = w.strip()
            if w and w not in out:
                out.append(w)
    return out


W = hint_words()
CONF = {
    "hot": {"hotwords": " ".join(W)},
    "prompt": {"initial_prompt": "프로야구 중계 해설입니다. " + ", ".join(W) + "."},
}


def run(names):
    import ctypes
    import os
    import gentle  # noqa: F401
    sys.path.insert(0, str(ROOT / "backend"))
    d = Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/lib/ollama/cuda_v12"
    if d.exists():
        os.add_dll_directory(str(d)); os.environ["PATH"] = f"{d}{os.pathsep}{os.environ['PATH']}"; ctypes.CDLL(str(d / "cublas64_12.dll"))
    import bench_stt as bs
    from pipeline import stt
    m = bs.WhisperModel(str(ROOT / "data_ext/whisper-large-v3-turbo"), device="cuda", compute_type="int8_float16", cpu_threads=2)
    for g, v in GAMES.items():
        a = stt._decode_audio(ROOT / f"videos/{v}.mp4")
        for n in names:
            (ROOT / f"eval_cache/{g}/turbo_{n}.json").write_text(json.dumps(bs.run_chunk(m, a, CONF[n]), ensure_ascii=False), encoding="utf-8")
            print(g, n, flush=True)


def compare(names):
    import term_lora as T
    by_chunk = lambda segs: {s["at"]: " ".join(x["text"] for x in segs if x["at"] == s["at"]) for s in segs}
    name = lambda ids: ", ".join(T.BY[t]["term"] for t in ids) or "-"
    L = ["# 받아쓰기 비교 (새 경기 10~14차, 원래 Whisper 기준)", "", f"힌트 단어 {len(W)}개: {' '.join(W)}", ""]
    summary = []
    for n in names:
        rows, tot_b, tot_h = [], 0, 0
        for g in GAMES:
            B = by_chunk(json.loads((ROOT / f"eval_cache/{g}/turbo.json").read_text(encoding="utf-8")))
            H = by_chunk(json.loads((ROOT / f"eval_cache/{g}/turbo_{n}.json").read_text(encoding="utf-8")))
            for at in sorted(set(B) | set(H)):
                b, h = B.get(at, ""), H.get(at, "")
                kb, kh = [t for t, _ in T.find(b)], [t for t, _ in T.find(h)]
                tot_b += len(kb); tot_h += len(kh)
                if sorted(kb) != sorted(kh):
                    rows.append((g, at, b, h, kb, kh))
        summary.append((n, tot_b, tot_h, len(rows)))
        L += [f"## {n}", "", f"단어 찾기로 잡힌 용어: 힌트 없음 {tot_b} → {n} {tot_h}. 잡힌 용어가 달라진 조각 {len(rows)}개.", "",
              "| 경기 | 초 | 힌트 없음 | 힌트 | 용어 (없음 → 힌트) |", "|---|---|---|---|---|"]
        for g, at, b, h, kb, kh in rows:
            L.append(f"| {g[4:]}차 | {at:.0f} | {b} | {h} | {name(kb)} → {name(kh)} |")
        L.append("")
    doc = "받아쓰기_학습_비교.md" if all(n.startswith("ft") for n in names) else "받아쓰기_힌트_비교.md"
    (ROOT / "docs/설계" / doc).write_text("\n".join(L) + "\n", encoding="utf-8")
    for s in summary:
        print("%s: 용어 %d → %d, 달라진 조각 %d" % s)


if __name__ == "__main__":
    cmd, names = sys.argv[1], sys.argv[2:] or list(CONF)
    {"run": run, "compare": compare}[cmd](names)
