r"""해설에서 '지금 상황'(아웃·주자·볼카운트)을 얼마나 바르게 알아듣는지 — 점수판 판독값을 정답으로
  python -X utf8 tools\score_situation.py [--show]
실시간 조건 받아쓰기(turbo) 조각마다 js/situation.js의 hear()로 그 조각에서 말한 상황만 뽑고,
같은 때(조각 시작 15초 전 ~ 끝 5초 뒤) 점수판 상태 중 하나와 같으면 맞음. 점수판이 그 무렵 안 보였으면 채점에서 뺌."""
import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import score_listen as sl  # noqa: E402

S = json.loads((ROOT / "eval_cache/steps.json").read_text(encoding="utf-8"))
F = {k: json.loads((ROOT / f"eval_cache/live_stt/turbo/{k}.json").read_text(encoding="utf-8")) for k in S}
for n in ("test10", "test11", "test12", "test13", "test14"):
    S[n] = json.loads((ROOT / f"eval_cache/{n}/steps.json").read_text(encoding="utf-8"))
    F[n] = json.loads((ROOT / f"eval_cache/{n}/turbo.json").read_text(encoding="utf-8"))
code = "\n".join((ROOT / "js" / f).read_text(encoding="utf-8") for f in ("rules.js", "commentary.js", "situation.js"))
JS = """const F=__F__;const out={};
for (const [k, segs] of Object.entries(F)) out[k] = segs.map(s => { const x = Situation.create(); x.hear(Commentary.clean(s.text)); return {t:s.start, e:s.end, text:s.text, h:x.get()}; }).filter(r => Object.keys(r.h).length);
document.body.textContent='RESULT'+JSON.stringify(out)+'END';"""
tmp = Path(tempfile.mkdtemp())
page = tmp / "p.html"
page.write_text('<!doctype html><meta charset="utf-8"><body><script>' + (code + JS.replace("__F__", json.dumps(F, ensure_ascii=False))).replace("</script", "<\\/script") + "</script>", encoding="utf-8")
r = subprocess.run([sl.EDGE, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'prof'}", "--virtual-time-budget=20000", "--dump-dom", page.as_uri()], capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
R = json.loads(re.search(r"RESULT(\{.*\})END", html.unescape(r.stdout.decode("utf-8", "replace")), re.S).group(1))

BASES = {"주자 없음": (0, 0, 0), "주자 1루": (1, 0, 0), "주자 2루": (0, 1, 0), "주자 3루": (0, 0, 1), "주자 1·2루": (1, 1, 0), "주자 1·3루": (1, 0, 1), "주자 2·3루": (0, 1, 1), "만루": (1, 1, 1)}
tot = {f: [0, 0, 0] for f in ("outs", "bases", "count")}  # 맞음, 틀림, 점수판 없음
wrong = []
for k, rows in R.items():
    steps = S[k]["steps"]
    for row in rows:
        near = [s["state"] for s in steps if row["t"] - 15 <= s["t"] <= row["e"] + 5] or [s["state"] for s in steps if s["t"] <= row["t"]][-1:]
        if near and row["t"] - max(s["t"] for s in steps if s["state"] in near) > 60:
            near = []
        for f, v in row["h"].items():
            if f not in tot:
                continue
            if not near:
                tot[f][2] += 1
                continue
            if f == "outs":
                ok = any(st["outs"] == v for st in near)
            elif f == "bases":
                ok = any(tuple(int(b) for b in st["bases"]) == BASES.get(v) for st in near)
            else:
                b, s_ = map(int, re.findall(r"\d", v))
                ok = any((st["balls"], st["strikes"]) == (b, s_) for st in near)
            tot[f][0 if ok else 1] += 1
            if not ok:
                wrong.append((k, round(row["t"]), f, v, row["text"][:50]))
for f, (a, b, c) in tot.items():
    print(f"{f:6s} 알아들음 {a + b + c:3d}  맞음 {a:3d}  틀림 {b:3d}  (점수판 없어 못 잼 {c})  정확도 {a / max(1, a + b):.2f}")
if "--show" in sys.argv:
    for w in wrong:
        print("  틀림", *w)
