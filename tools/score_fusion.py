r"""
해설 + 점수판 보조(js/listener.js)를 실시간 순서로 재생해 채점
  1) 저장해 둔 점수판 판독값으로 스텝을 다시 만듦 (backend 가상환경 필요, 한 번만)
     backend\.venv\Scripts\python.exe -X utf8 tools\score_fusion.py steps
  2) python -X utf8 tools\score_fusion.py <받아쓰기 방식> [--errors]
"""
import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
STEPS = ROOT / "eval_cache/steps.json"


def dump_steps():
    sys.path.insert(0, str(ROOT / "backend"))
    import bench_stt as bs
    from config import ROI_DIR
    from pipeline.jobs import Job
    from pipeline.scoreboard import load_roi
    s = (ROOT / "js/eval.js").read_text(encoding="utf-8")
    out = {}
    for k, v in bs.CLIPS.items():
        roi = re.search(r"\n    %s: \{.*?roi: \"(\w+)\"" % k, s, re.S).group(1)
        got = {"steps": [], "k": []}

        class J(Job):
            def publish(self, m):
                if m["type"] == "step":
                    got["steps"].append({x: m[x] for x in ("t", "since", "state")})
                elif m["type"] == "kgraphic":
                    got["k"].append(m["t"])
                elif m["type"] == "error":
                    print(k, m)
        J(ROOT / f"videos/{v}.mp4", None, roi, None, cache=True)._run_frames(load_roi(ROI_DIR / f"{roi}.json"))
        out[k] = got
        print(k, len(got["steps"]), got["k"], flush=True)
    STEPS.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")


JS = """
const F=__F__, S=__S__, ML=__ML__, out={};let KEY=null;
const CommentaryML={detect:(x,tau=0.6)=>{const r=(ML[KEY]||{})[x];return r&&r[1]>=tau?{type:r[0]==="out"?"field_out":r[0],p:r[1]}:null}};
for (const [arm, o] of Object.entries(__ARMS__)) { out[arm]={};
  for (const k of Object.keys(S)) {
    KEY=k; const L=Listener.create(o), ev=[];
    const items=[...F[k].map(s=>({at:(s.at??s.end)+0.8,seg:s})), ...S[k].steps.map(s=>({at:s.t+5.5,step:s})), ...S[k].k.map(t=>({at:t+0.5,k:t})), ...(S[k].hr||[]).map(t=>({at:t+0.6,hr:t}))].sort((a,b)=>a.at-b.at);
    for (const it of items) {
      for (const e of L.tick(it.at)) ev.push({...e,shown:it.at});
      if (it.seg) { for (const e of L.seg(it.seg)) ev.push({...e,shown:it.at}); }
      else if (it.hr!=null) { const e=L.hrgraphic(it.hr); if(e) ev.push({...e,shown:it.at}); }
      else if (it.step) L.step(it.step); else if (o.board!==false) L.kgraphic(it.k);
    }
    for (const e of L.tick(1e9)) ev.push({...e,shown:306});
    out[arm][k]=ev.map(e=>({t:e.t,type:e.type,src:e.src,ml:!!e.ml,basic:!!(RULES[e.type]||{}).basic,quote:e.quote||"",shown:e.shown}));
  } }
document.body.textContent='RESULT'+JSON.stringify(out)+'END';
"""


def run(mode, arms):
    import score_listen as sl
    T = sl.truth()
    feeds = {k: json.loads((ROOT / "eval_cache/live_stt" / mode / f"{k}.json").read_text(encoding="utf-8")) for k in T}
    S = json.loads(STEPS.read_text(encoding="utf-8"))
    files = ["rules.js", "learned.js", "plays_model.js", "plays.js", "engine.js", "feed.js", "commentary.js", "listener.js"]
    code = "\n".join((ROOT / "js" / f).read_text(encoding="utf-8") for f in files)
    ml = ROOT / f"eval_cache/ml_logo_{mode}.json"
    js = JS.replace("__ML__", ml.read_text(encoding="utf-8") if ml.exists() else "{}").replace("__F__", json.dumps(feeds, ensure_ascii=False)).replace("__S__", json.dumps(S, ensure_ascii=False)).replace("__ARMS__", json.dumps(arms))
    tmp = Path(tempfile.mkdtemp())
    page = tmp / "p.html"
    page.write_text('<!doctype html><meta charset="utf-8"><body><script>' + (code + js).replace("</script", "<\\/script") + "</script>", encoding="utf-8")
    r = subprocess.run([sl.EDGE, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'prof'}", "--virtual-time-budget=30000", "--dump-dom", page.as_uri()],
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=240)
    m = re.search(r"RESULT(\{.*\})END", html.unescape(r.stdout.decode("utf-8", "replace")), re.S)
    assert m, r.stdout[-800:]
    return T, json.loads(m.group(1))


if __name__ == "__main__":
    if sys.argv[1] == "steps":
        dump_steps()
    else:
        import score_listen as sl
        T, R = run(sys.argv[1], {"해설 규칙": {"ml": False, "board": False}, "해설 규칙+학습*": {"board": False}, "점수판만 보조": {"ml": False}, "전부 τ0.85*": {"tau": 0.85}, "전부*": {}})
        for a, r in R.items():
            sl.report(a, r, T, "--errors" in sys.argv and a == "전부*")
            lat = sorted(e["shown"] - e["t"] for k in r for e in r[k])
            if lat:
                print(f"    설명 {len(lat)}개 (해설 {sum(e['src'] == 'voice' for k in r for e in r[k])}), 늦음 중앙값 {lat[len(lat) // 2]:.1f}초")
        print("* 학습 분류기는 그 경기를 뺀 모델(경기 하나 빼기). 점수판 규칙·낱말 규칙은 이 구간을 보고 만든 것")
