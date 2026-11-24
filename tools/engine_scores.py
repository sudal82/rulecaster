r"""
점수판 변화 목록을 실제 engine.js(해설 없음)에 넣어 후보 점수와 자막을 받아 둠 (Edge 헤드리스)

실행:  python tools\engine_scores.py data_ext\kbo_pbp\pa_2026.json data_ext\kbo_pbp\engine_scores.json <임시 폴더>
"""
import html
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
JS = """
const T = __T__, SIX = ["strikeout","walk","hbp","double_play","sac_bunt","sac_fly"];
const bs = (m) => [0,1,2].map((i) => !!(m >> i & 1));
const teams = {away: "A", home: "H"};
const out = T.map(([b,s,o,b0,end,dout,b1,runs]) => {
  const p = {inning: 5, half: "top", balls: b, strikes: s, outs: o, bases: bs(b0), score: {away: 0, home: 0}, teams};
  const c = end ? {inning: 5, half: "bottom", balls: 0, strikes: 0, outs: 0, bases: bs(0), score: {away: runs, home: 0}, teams}
                : {inning: 5, half: "top", balls: 0, strikes: 0, outs: o + dout, bases: bs(b1), score: {away: runs, home: 0}, teams};
  const cand = Engine.score(p, c, "", [], {});
  const ev = Engine.detect(p, c, "", null, false, {}).event;
  return [SIX.map((id) => +((cand.find((x) => x.type === id) || {}).conf || 0).toFixed(4)), ev ? ev.type : null];
});
document.body.textContent = "RESULT" + JSON.stringify(out) + "END";
"""


def main(src, dst, tmp):
    rows = json.loads(Path(src).read_text(encoding="utf-8"))
    trans = sorted({tuple(r[2:6] + r[8:12]) for r in rows})
    tmp = Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    code = "\n".join((ROOT / "js" / f).read_text(encoding="utf-8") for f in ("rules.js", "engine.js"))
    page = tmp / "engine_run.html"
    page.write_text('<!doctype html><meta charset="utf-8"><body><script>' + code + JS.replace("__T__", json.dumps(trans)) + "</script>", encoding="utf-8")
    r = subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'prof'}", "--virtual-time-budget=5000",
                        "--dump-dom", page.as_uri()], capture_output=True, stdin=subprocess.DEVNULL, timeout=90)
    m = re.search(r"RESULT(\[.*\])END", html.unescape(r.stdout.decode("utf-8", "replace")), re.S)
    assert m, r.stdout[-500:] + r.stderr[-500:]
    res = json.loads(m.group(1))
    assert len(res) == len(trans)
    Path(dst).write_text(json.dumps([[list(t), *x] for t, x in zip(trans, res)]), encoding="utf-8")
    print(len(res), "가지 계산")


main(*sys.argv[1:4])
