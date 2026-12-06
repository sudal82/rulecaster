r"""10차 시험: 실시간 조건 받아쓰기 + 점수판 자동 선택 → js/listener.js 채점
  backend\.venv\Scripts\python.exe -X utf8 tools\run_test10.py prep   (받아쓰기·점수판 스텝)
  python -X utf8 tools\run_test10.py score"""
import ctypes, html, json, os, re, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
C = ROOT / "eval_cache/test10"


def prep():
    import gentle
    sys.path.insert(0, str(ROOT / "backend"))
    import bench_stt as bs
    from pipeline import jobs, stt
    from pipeline.scoreboard import load_roi
    from config import ROI_DIR
    C.mkdir(parents=True, exist_ok=True)
    v = ROOT / "videos/spo1_5to10min.mp4"
    score = jobs.pick_roi(v, sorted(p.stem for p in ROI_DIR.glob("*.json")))
    name = max(score, key=score.get)
    print("점수판", name, score, flush=True)
    got = {"roi": name, "score": score, "steps": [], "k": []}

    class J(jobs.Job):
        def publish(self, m):
            if m["type"] == "step": got["steps"].append({x: m[x] for x in ("t", "since", "state")})
            elif m["type"] == "kgraphic": got["k"].append(m["t"])
            elif m["type"] == "error": print(m)
    if score[name] >= 3:
        J(v, None, name, None, cache=True)._run_frames(load_roi(ROI_DIR / f"{name}.json"))
    (C / "steps.json").write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
    d = Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/lib/ollama/cuda_v12"
    os.add_dll_directory(str(d)); os.environ["PATH"] = f"{d}{os.pathsep}{os.environ['PATH']}"; ctypes.CDLL(str(d / "cublas64_12.dll"))
    a = stt._decode_audio(v)
    for n, path in (("turbo", str(ROOT / "data_ext/whisper-large-v3-turbo")), ("small", "small")):
        m = bs.WhisperModel(path, device="cuda", compute_type="int8_float16", cpu_threads=2)
        (C / f"{n}.json").write_text(json.dumps(bs.run_chunk(m, a, {}), ensure_ascii=False), encoding="utf-8")
        del m
        print(n, flush=True)


def score():
    import score_fusion as sf, score_listen as sl
    g = json.loads((ROOT / "eval_results/test10_ground_truth.json").read_text(encoding="utf-8"))
    S = json.loads((C / "steps.json").read_text(encoding="utf-8"))
    F = {n: json.loads((C / f"{n}.json").read_text(encoding="utf-8")) for n in ("turbo", "small")}
    files = ["rules.js", "learned.js", "plays_model.js", "plays.js", "engine.js", "feed.js", "commentary_model.js", "commentary_ml.js", "commentary.js", "listener.js"]
    code = "\n".join((ROOT / "js" / f).read_text(encoding="utf-8") for f in files)
    body = sf.JS.split("const F=__F__")[0] + "const F=__F__, S=__S__, out={};" + sf.JS[sf.JS.index("\nfor (const [arm, o]"):].replace("KEY=k; ", "").replace("F[k].map", "F[o.stt].map")
    arms = {"전부(turbo)": {"stt": "turbo", "ml": False}, "해설만(turbo)": {"stt": "turbo", "ml": False, "board": False}, "전부(small)": {"stt": "small"}}
    js = body.replace("__F__", json.dumps(F, ensure_ascii=False)).replace("__S__", json.dumps({"test10": S}, ensure_ascii=False)).replace("__ARMS__", json.dumps(arms, ensure_ascii=False))
    tmp = Path(tempfile.mkdtemp()); page = tmp / "p.html"
    page.write_text('<!doctype html><meta charset="utf-8"><body><script>' + (code + js).replace("</script", "<\\/script") + "</script>", encoding="utf-8")
    r = subprocess.run([sl.EDGE, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'prof'}", "--virtual-time-budget=20000", "--dump-dom", page.as_uri()], capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
    R = json.loads(re.search(r"RESULT(\{.*\})END", html.unescape(r.stdout.decode("utf-8", "replace")), re.S).group(1))
    tr = [[e["t"], e["type"]] for e in g["events"]]
    out = {}
    grp = {"ground_out": "out", "fly_out": "out", "field_out": "out"}
    for a in arms:
        ev = R[a]["test10"]
        rules, basic = [e for e in ev if not e["basic"]], [e for e in ev if e["basic"]]
        tp, fp, fn = sl.score(tr, rules)
        tp8 = sum(any(y == e["type"] and abs(e["t"] - t) <= 8 for e in rules) for t, y in tr)
        bt = [(e["t"], e["type"].split("|")) for e in g["basic"]]
        ok = [e for e in basic if any(grp.get(e["type"], e["type"]) in ys and t - 45 * (ys == ["home_run"]) - 25 * (ys != ["home_run"]) <= e["t"] <= t + 10 for t, ys in bt)]
        out[a] = {"tp": len(tp), "fp": len(fp), "fn": len(fn), "f1": round(2 * len(tp) / (2 * len(tp) + len(fp) + len(fn)), 3), "±8초 안 정답": f"{tp8}/{len(tr)}",
                  "기본 낸 것": len(basic), "기본 맞음": len(ok), "놓침": fn, "오감지": [[round(e["t"]), e["type"], e["src"], e["quote"]] for e in fp],
                  "모두": [[round(e["t"], 1), round(e["shown"], 1), e["type"], e["src"], e["quote"][:40]] for e in ev]}
    out["roi"] = [S["roi"], S["score"]]
    (ROOT / "eval_results/test10_2026-11-25.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


{"prep": prep, "score": score}[sys.argv[1]]()
