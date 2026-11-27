r"""6회 수정 전후 비교 (12구간 + 준PO 1차전, 실시간 조건)
  python -X utf8 tools\compare_round6.py          현재 코드: HOME RUN 그래픽 있음/없음, turbo/small
  python -X utf8 tools\compare_round6.py --old    커밋 HEAD의 js로 (수정 전)
10차 공식 결과 파일(eval_results/test10_2026-11-25.json)은 건드리지 않음 → eval_cache/round6_*.json"""
import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import score_fusion as sf  # noqa: E402
import score_listen as sl  # noqa: E402

GIT = r"C:\Program Files\Git\cmd\git.exe"
OLD = "--old" in sys.argv
SKIP = [a[7:] for a in sys.argv if a.startswith("--skip=")]  # 바꾼 파일을 HEAD로 되돌려 하나씩 확인
read = lambda p: subprocess.run([GIT, "show", f"HEAD:{p}"], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
js = lambda f: read(f"js/{f}") if OLD or f in SKIP else (ROOT / "js" / f).read_text(encoding="utf-8")

T = sl.truth()
for n in ("test10", "test11", "test12", "test13", "test14"):
    T[n] = [[e["t"], e["type"]] for e in json.loads((ROOT / f"eval_results/{n}_ground_truth.json").read_text(encoding="utf-8"))["events"]]
S = json.loads(sf.STEPS.read_text(encoding="utf-8"))
for n in ("test10", "test11", "test12", "test13", "test14"):
    S[n] = json.loads((ROOT / f"eval_cache/{n}/steps.json").read_text(encoding="utf-8"))
hr = ROOT / "eval_cache/hr.json"
if hr.exists() and "--nohr" not in sys.argv and not OLD:
    for k, h in json.loads(hr.read_text(encoding="utf-8")).items():
        if k in ("test11", "test12", "test13", "test14"):
            continue
        first = []
        for t, _ in h:
            if not first or t - first[-1] > 30:
                first.append(t)
        S[k]["hr"] = first
feed = lambda m, k: json.loads((ROOT / (f"eval_cache/{k}/{"small" if m == "now" else m}.json" if k in ("test10", "test11", "test12", "test13", "test14") else f"eval_cache/live_stt/{m}/{k}.json")).read_text(encoding="utf-8"))
files = ["rules.js", "learned.js", "plays_model.js", "plays.js", "engine.js", "feed.js", "commentary.js", "listener.js"]
code = "\n".join(js(f) for f in files)
ARMS = {"전부": {"ml": False}, "해설만": {"ml": False, "board": False}}
from run_test11 import score_any  # noqa: E402
OPT = {n: [(o["t"], o["type"]) for o in json.loads((ROOT / f"eval_results/{n}_ground_truth.json").read_text(encoding="utf-8")).get("optional", [])] for n in ("test12", "test14")}
res = {}
for mode in ("turbo", "now"):
    F = {k: feed(mode, k) for k in T}
    body = sf.JS.replace("__ML__", "{}").replace("__F__", json.dumps(F, ensure_ascii=False)).replace("__S__", json.dumps(S, ensure_ascii=False)).replace("__ARMS__", json.dumps(ARMS, ensure_ascii=False))
    if OLD:
        body = body.replace('L.hrgraphic(it.hr)', 'null')
    tmp = Path(tempfile.mkdtemp())
    page = tmp / "p.html"
    page.write_text('<!doctype html><meta charset="utf-8"><body><script>' + (code + body).replace("</script", "<\\/script") + "</script>", encoding="utf-8")
    r = subprocess.run([sl.EDGE, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'prof'}", "--virtual-time-budget=30000", "--dump-dom", page.as_uri()], capture_output=True, stdin=subprocess.DEVNULL, timeout=240)
    m = re.search(r"RESULT(\{.*\})END", html.unescape(r.stdout.decode("utf-8", "replace")), re.S)
    assert m, r.stdout[-800:]
    R = json.loads(m.group(1))
    for arm in ARMS:
        for grp, ks in (("개발12", [k for k in T if not k.startswith("test1")]), ("준PO1", ["test10"]), ("준PO3", ["test11"]), ("PO3", ["test12"]), ("PO4", ["test13"]), ("PO5", ["test14"])):
            a = b = c = 0
            for k in ks:
                opt = OPT.get(k, [])
                tp, fp, fn = score_any(T[k], [e for e in R[arm][k] if not e["basic"] and not any(e["type"] == y and t - 25 <= e["t"] <= t + 10 for t, y in opt)])
                a, b, c = a + len(tp), b + len(fp), c + len(fn)
                if "--errors" in sys.argv and arm == "전부" and mode == "turbo":
                    for e in fp: print("   오감지", k, round(e["t"], 1), e["type"], e["src"], e["quote"][:40])
                    for e in fn: print("   놓침", k, e)
            print(f"{mode:5} {arm:4} {grp}: {2 * a / (2 * a + b + c):.3f} ({a}/{b}/{c})  기본플레이 {sum(e['basic'] for k in ks for e in R[arm][k])}개")
    res[mode] = R
    if mode == "turbo":
        for k in T:
            print("  홈런", k, [(round(e["t"], 1), round(e["shown"], 1), e["src"]) for e in R["전부"][k] if e["type"] == "home_run"]) if any(e["type"] == "home_run" for e in R["전부"][k]) else None
        print("  준PO1:", *[f"\n    {e['t']:.1f}→{e['shown']:.1f} {e['type']} {e['src']} {e['quote'][:40]}" for e in R["전부"]["test10"]])
(ROOT / f"eval_cache/round6_{'old' if OLD else 'new'}.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
