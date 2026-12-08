# 평가용 정답 세트 초안: 새 경기 10~14차 받아쓰기(turbo)에 "말한 용어"를 단어 찾기로 자동으로 붙인다.
# 사람이 확인할 초안이다. 출력: data/eval_terms_draft.json, docs/설계/정답세트_초안.csv
# 실행: python -X utf8 tools/draft_term_answers.py
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAMES = {  # 학습(정규시즌 하이라이트 12경기)과 겹치지 않는 새 경기
    "test10": "10차", "test11": "11차", "test12": "12차", "test13": "13차", "test14": "14차"}
D = json.loads((ROOT / "data/terms.json").read_text(encoding="utf-8"))
terms, NOT_TERM = D["terms"], D["not_term"]  # 일상어 목록은 화면(js/terms_catch.js)과 같은 것
ctx = {t["id"]: t["context_check"] for t in terms}
name = {t["id"]: t["term"] for t in terms}
# 긴 별칭부터 맞춰서 "볼넷" 안의 "볼", "태그업" 안의 "태그"를 따로 세지 않게 한다
# 뜻이 하나뿐인 용어를 ◆(문맥 확인) 용어보다 먼저 맞춤: "땅볼입니다"는 볼이 아니라 땅볼, "대타 임병욱"은 타임이 아니라 대타
aliases = sorted(((a.replace(" ", ""), t["id"]) for t in terms for a in t["aliases"]),
                 key=lambda x: (ctx[x[1]], -len(x[0])))


def catch(text):
    s = text.replace(" ", "")
    for w in NOT_TERM:
        s = s.replace(w.replace(" ", ""), "□" * len(w.replace(" ", "")))
    found = []
    for a, tid in aliases:
        i = s.find(a)
        while i >= 0:
            s = s[:i] + "■" * len(a) + s[i + len(a):]
            if tid not in found:
                found.append(tid)
            i = s.find(a)
    return found


rows = []
for d, label in GAMES.items():
    for k, seg in enumerate(json.loads((ROOT / "eval_cache" / d / "turbo.json").read_text(encoding="utf-8"))):
        f = catch(seg["text"])
        rows.append({"game": label, "idx": k, "start": round(seg["start"], 1), "end": round(seg["end"], 1),
                     "text": seg["text"].strip(), "auto": f,
                     "check": [x for x in f if ctx[x]]})

(ROOT / "data/eval_terms_draft.json").write_text(json.dumps(
    {"note": "단어 찾기로 자동으로 붙인 초안. 사람 확인 전. 'answer'를 채우면 정답이 됨.",
     "rows": [dict(r, answer=None) for r in rows]}, ensure_ascii=False, indent=1), encoding="utf-8")

with open(ROOT / "docs/설계/정답세트_초안.csv", "w", encoding="utf-8-sig", newline="") as fp:
    w = csv.writer(fp)
    w.writerow(["경기", "번호", "시작(초)", "해설", "자동으로 잡은 용어", "문맥 확인 필요", "고칠 것 (빠진 용어 + / 틀린 용어 -)"])
    for r in rows:
        w.writerow([r["game"], r["idx"], r["start"], r["text"],
                    ", ".join(name[x] for x in r["auto"]), ", ".join(name[x] for x in r["check"]), ""])

hit = [r for r in rows if r["auto"]]
from collections import Counter
c = Counter(x for r in rows for x in r["auto"])
print(f"문장 {len(rows)}개, 용어 잡힌 문장 {len(hit)}개, 문맥 확인 {sum(bool(r['check']) for r in rows)}개")
print(", ".join(f"{name[k]} {v}" for k, v in c.most_common()))
