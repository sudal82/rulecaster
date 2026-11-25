r"""
해설만 듣는 엔진(js/commentary.js)을 받아쓰기 파일에 돌려 채점 (Edge 헤드리스로 실제 JS 실행)
  정답: js/eval.js의 규칙 정답(102개). 해설 시각이 정답 시각 -25~+10초면 맞음. 기본 플레이(안타·아웃 등)는 따로 셈
실행:  python -X utf8 tools\score_listen.py <방식> [<방식> ...] [--errors]
"""
import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"


def truth():
    s = (ROOT / "js/eval.js").read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"\n    (\w+): \{\s+name:.*?truth: \[(.*?)\],\s*(?://[^\n]*)?\n    \}", s, re.S):
        if m.group(1) != "synthetic":
            out[m.group(1)] = [[float(a), b] for a, b in re.findall(r'\[([\d.]+), "(\w+)"\]', m.group(2))]
    return out


def run_js(feeds, extra_js=""):
    code = "\n".join((ROOT / "js" / f).read_text(encoding="utf-8") for f in ("rules.js", "commentary.js"))
    js = f"""const F={json.dumps(feeds, ensure_ascii=False)};const out={{}};
for(const [n,cs] of Object.entries(F)){{out[n]={{}};for(const [k,segs] of Object.entries(cs)){{const c=Commentary.create({extra_js});
out[n][k]=segs.map(s=>{{const e=c.hear(s);return e&&{{t:e.t,type:e.type,basic:!!(RULES[e.type]||{{}}).basic,quote:e.quote,at:s.at}}}}).filter(Boolean);}}}}
document.body.textContent='RESULT'+JSON.stringify(out)+'END';"""
    tmp = Path(tempfile.mkdtemp())
    page = tmp / "p.html"
    page.write_text('<!doctype html><meta charset="utf-8"><body><script>' + code + js.replace("</script", "<\\/script") + "</script>", encoding="utf-8")
    r = subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'prof'}", "--virtual-time-budget=20000", "--dump-dom", page.as_uri()],
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    m = re.search(r"RESULT(\{.*\})END", html.unescape(r.stdout.decode("utf-8", "replace")), re.S)
    assert m, r.stdout[-800:]
    return json.loads(m.group(1))


def score(tr, ev):
    used, tp, fp = set(), [], []
    for e in ev:
        j = next((j for j, (t, y) in enumerate(tr) if j not in used and y == e["type"] and t - 25 <= e["t"] <= t + 10), None)
        if j is None:
            fp.append(e)
        else:
            used.add(j)
            tp.append((tr[j], e))
    return tp, fp, [x for j, x in enumerate(tr) if j not in used]


def report(name, res, T, errors=False):
    tot, noinn, n_basic = [0, 0, 0], [0, 0, 0], 0
    lines, per = [], {}
    for k, tr in T.items():
        ev = [e for e in res.get(k, []) if not e["basic"]]
        n_basic += len(res.get(k, [])) - len(ev)
        tp, fp, fn = score(tr, ev)
        for arr, key in ((tp, 0), (fp, 1), (fn, 2)):
            for x in arr:
                y = x[0][1] if key == 0 else x["type"] if key == 1 else x[1]
                tot[key] += 1
                if y != "inning_end":
                    noinn[key] += 1
                per.setdefault(y, [0, 0, 0])[key] += 1
        lines += [f"  {k} 오감지 {e['t']:.0f} {e['type']} | {e['quote'][:50]}" for e in fp] + [f"  {k} 놓침 {t:.0f} {y}" for t, y in fn if y != "inning_end"]
    f = lambda a: 2 * a[0] / max(1, 2 * a[0] + a[1] + a[2])
    print(f"{name:14s} 전체 {f(tot):.3f} {tuple(tot)} | 공수교대 제외 {f(noinn):.3f} {tuple(noinn)} | 기본 플레이 {n_basic}개")
    if errors:
        print("\n".join(lines))
        print({y: tuple(v) for y, v in sorted(per.items(), key=lambda x: -sum(x[1]))})
    return tot, noinn


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    T = truth()
    assert sum(map(len, T.values())) == 102, {k: len(v) for k, v in T.items()}
    feeds = {n: {k: json.loads((ROOT / "eval_cache/live_stt" / n / f"{k}.json").read_text(encoding="utf-8")) for k in T} for n in names}
    R = run_js(feeds)
    for n in names:
        report(n, R[n], T, "--errors" in sys.argv)
