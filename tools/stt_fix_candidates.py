r"""
Whisper 학습 준비 1단계: 학습용 실제 해설(정규시즌 12경기 + 개발 12구간)의 받아쓴 글에서
"용어를 잘못 받아쓴 것 같은 곳" 후보를 뽑는다. 평가 경기(새 경기 10~14차)는 보지 않는다.
  - 소리 비교: 문장 속 글자 조각이 용어 별칭과 자모로 많이 닮았는데 똑같지는 않은 곳 (예: 적신타 ↔ 적시타)
  - 일상어 목록(득점권·타이밍 등)과 이미 맞게 잡힌 용어 자리는 뺀다
  python -X utf8 tools\stt_fix_candidates.py   → eval_cache/stt_fix/candidates.json, docs/설계/받아쓰기_고칠후보.csv
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.argv = sys.argv[:1]
import term_lora as T  # noqa: E402

OUT = ROOT / "eval_cache/stt_fix"
OUT.mkdir(parents=True, exist_ok=True)
TH = 0.7  # 이 이상 닮으면 후보 (흔든 용어의 대부분이 이 위)


def source_files():
    for f in T.TRAIN_FILES:
        p = Path(f)
        name = p.parent.name if p.parent.name.startswith("rs") else p.stem
        yield name, p


def spans(text):
    """띄어쓰기를 지운 글에서, 일상어·이미 잡힌 용어 자리를 가린 글"""
    s = text.replace(" ", "")
    for w in T.NOT_TERM:
        w = w.replace(" ", "")
        s = s.replace(w, "□" * len(w))
    for a, _, _ in T.ALIASES:
        s = s.replace(a, "■" * len(a))
    return s


def candidates(text):
    s, out = spans(text), {}
    for t in T.TERMS:
        for a in t["aliases"]:
            a = a.replace(" ", "")
            if len(a) < 2:
                continue
            ja = T._jamo(a)
            for L in (len(a) - 1, len(a), len(a) + 1):
                if L < 2:
                    continue
                for i in range(0, len(s) - L + 1):
                    piece = s[i:i + L]
                    if "□" in piece or "■" in piece:
                        continue
                    jb = T._jamo(piece)
                    sim = 1 - T._lev(ja, jb) / max(len(ja), len(jb))
                    if sim >= TH and piece != a and (piece not in out or sim > out[piece][2]):
                        out[piece] = (t["id"], a, sim)
    return [{"heard": k, "term": v[0], "alias": v[1], "sim": round(v[2], 2)} for k, v in out.items()]


def main():
    rows = []
    for name, p in source_files():
        for k, seg in enumerate(json.loads(p.read_text(encoding="utf-8"))):
            c = candidates(seg["text"])
            if c:
                rows.append({"src": name, "idx": k, "start": seg["start"], "end": seg["end"], "text": seg["text"], "cands": c})
    (OUT / "candidates.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    with open(ROOT / "docs/설계/받아쓰기_고칠후보.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["자료", "번호", "시작", "받아쓴 글", "들린 말", "후보 용어", "닮은 정도", "고친 글(확인 후)"])
        for r in rows:
            for c in r["cands"]:
                w.writerow([r["src"], r["idx"], f"{r['start']:.1f}", r["text"], c["heard"], c["alias"], c["sim"], ""])
    print(f"후보 문장 {len(rows)}, 후보 {sum(len(r['cands']) for r in rows)}")


if __name__ == "__main__":
    main()
