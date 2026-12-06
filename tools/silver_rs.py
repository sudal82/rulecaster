r"""정규시즌 12경기 실제 해설에 자동 정답(약한 라벨) 붙이기 → LoRA 학습 데이터
  python -X utf8 tools\silver_rs.py board     점수판만으로 상황 찾기 (rs 12경기 + 개발 12구간에서 점수판 라벨 정확도 확인)
  python -X utf8 tools\silver_rs.py lora      LoRA 1차가 rs 문장을 읽은 결과 (GPU)
  python -X utf8 tools\silver_rs.py build     두 근거가 맞는 문장만 정답으로 → eval_cache/rs/silver.json
원칙: 점수판(화면)과 해설 해석(규칙 또는 LoRA 1차)이 같은 종류라고 할 때만 그 문장을 양성으로. 상황과 먼 문장은 '결과 아님'.
개발 12구간 · 새 경기 10~14차 문장은 쓰지 않음 (평가용으로 남김)"""
import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import gentle  # noqa: E402,F401
import exp_llm_commentary as ex  # noqa: E402
import score_fusion as sf  # noqa: E402
import score_listen as sl  # noqa: E402
import train_commentary as tc  # noqa: E402

RS = ROOT / "eval_cache/rs"
KEYS = sorted(p.name for p in RS.iterdir() if p.is_dir() and (p / "steps.json").exists() and (p / "turbo.json").exists())


def rs_raw(k):
    return json.loads((RS / k / "turbo.json").read_text(encoding="utf-8"))


def rs_clauses(k):
    return [c for s in rs_raw(k) for c in tc.clauses(s)]


def run_board(S):
    files = ["rules.js", "learned.js", "plays_model.js", "plays.js", "engine.js", "feed.js", "commentary.js", "listener.js"]
    code = "\n".join((ROOT / "js" / f).read_text(encoding="utf-8") for f in files)
    F = {k: [] for k in S}
    js = sf.JS.replace("__ML__", "{}").replace("__F__", json.dumps(F, ensure_ascii=False)).replace("__S__", json.dumps(S, ensure_ascii=False)).replace("__ARMS__", json.dumps({"board": {"ml": False}}))
    tmp = Path(tempfile.mkdtemp())
    page = tmp / "p.html"
    page.write_text('<!doctype html><meta charset="utf-8"><body><script>' + (code + js).replace("</script", "<\\/script") + "</script>", encoding="utf-8")
    r = subprocess.run([sl.EDGE, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'prof'}", "--virtual-time-budget=30000", "--dump-dom", page.as_uri()], capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
    return json.loads(re.search(r"RESULT(\{.*\})END", html.unescape(r.stdout.decode("utf-8", "replace")), re.S).group(1))["board"]


def board():
    S = {k: json.loads((RS / k / "steps.json").read_text(encoding="utf-8")) for k in KEYS}
    S = {k: {"steps": v["steps"], "k": v.get("k", []), "hr": []} for k, v in S.items() if v["steps"]}
    ev = run_board(S)
    (RS / "board_events.json").write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")
    # 점수판 라벨이 얼마나 맞는지: 개발 12구간(정답 있음)에서 같은 방식으로
    T = sl.truth()
    SD = json.loads(sf.STEPS.read_text(encoding="utf-8"))
    SD = {k: {"steps": SD[k]["steps"], "k": SD[k].get("k", []), "hr": []} for k in T if k in SD}
    evd = run_board(SD)
    by = {}
    for k in SD:
        for e in evd[k]:
            if e["basic"]:
                continue
            ok = any(e["type"] in y.split("|") and t - 25 <= e["t"] <= t + 10 for t, y in T[k])
            b = by.setdefault(e["type"], [0, 0])
            b[0 if ok else 1] += 1
    (RS / "board_precision_dev.json").write_text(json.dumps(by, ensure_ascii=False, indent=1), encoding="utf-8")
    print("rs 점수판 장면:", {k: len([e for e in v if not e["basic"]]) for k, v in ev.items()})
    print("개발 구간 점수판 라벨 (맞음, 틀림):", by)


def lora(adapter=None, fout="lora1_raw.json"):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(ex.QWEN)
    tok.padding_side = "left"
    model = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(ex.QWEN, dtype=torch.bfloat16, device_map="cuda"), ROOT / f"data_ext/lora_v_{adapter}" if adapter else ex.LORA).eval()
    out = {}
    for k in sorted(p.name for p in RS.iterdir() if p.is_dir() and (p / "turbo.json").exists()):
        F = rs_clauses(k)
        prompts = [tok.apply_chat_template([{"role": "system", "content": ex.LORA_SYS}, {"role": "user", "content": ex.user_msg(F[i - 1]["text"] if i else "", s["text"])}], tokenize=False, add_generation_prompt=True) for i, s in enumerate(F)]
        rows = []
        for i in range(0, len(prompts), 8):
            enc = tok(prompts[i:i + 8], return_tensors="pt", padding=True).to("cuda")
            with torch.no_grad():
                go = model.generate(**enc, max_new_tokens=8, do_sample=False, pad_token_id=tok.pad_token_id, output_scores=True, return_dict_in_generate=True)
            p0 = torch.softmax(go.scores[0].float(), -1).max(-1).values.tolist()
            for row, c in zip(go.sequences[:, enc["input_ids"].shape[1]:], p0):
                t = tok.decode(row, skip_special_tokens=True).strip()
                s = t.split()[0].strip(".,:'\"") if t else "none"
                rows.append([s if s in ex.CLS else next((x for x in ex.CLS if x in s), "none"), round(c, 4)])
        out[k] = rows
        print("lora", k, flush=True)
    (RS / fout).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")


def build(lfile="lora1_raw.json", out="silver.json", lconf="0.5", minlen="0", far="20"):
    lconf, minlen, far = float(lconf), int(minlen), float(far)
    ev = json.loads((RS / "board_events.json").read_text(encoding="utf-8"))
    L = json.loads((RS / lfile).read_text(encoding="utf-8"))
    R = sl.run_js({"x": {k: rs_raw(k) for k in KEYS}}, "{ml:false}")["x"]
    pos, neg, stat = [], [], {"board_events": 0, "pos_rule": 0, "pos_lora": 0, "neg": 0}
    for k in KEYS:
        F = rs_clauses(k)
        bev = [e for e in ev.get(k, []) if e["type"] in ex.CLS]
        steps_t = [s["t"] for s in json.loads((RS / k / "steps.json").read_text(encoding="utf-8"))["steps"]]
        stat["board_events"] += len([e for e in bev if not e["basic"]])
        used = set()
        for e in bev:
            win = [i for i, c in enumerate(F) if e["t"] - 8 <= c["start"] <= e["t"] + 14]
            for i in win:
                why = None
                if any(r["type"] == e["type"] and abs(r["t"] - F[i]["start"]) < 3 for r in R[k]):
                    why = "pos_rule"
                elif L[k][i][0] == e["type"] and L[k][i][1] >= lconf:
                    why = "pos_lora"
                if why and i not in used and len(F[i]["text"].replace(" ", "")) >= minlen:
                    used.add(i)
                    stat[why] += 1
                    pos.append({"game": k, "prev": F[i - 1]["text"] if i else "", "text": F[i]["text"], "label": e["type"], "why": why})
        ref = [e["t"] for e in ev.get(k, [])] + steps_t
        for i, c in enumerate(F):
            hint = L[k][i][0] != "none" and L[k][i][1] >= 0.5 or any(abs(r["t"] - c["start"]) < 3 for r in R[k])
            if i not in used and not hint and all(abs(c["start"] - t) > far for t in ref):
                neg.append({"game": k, "prev": F[i - 1]["text"] if i else "", "text": c["text"], "label": "none"})
        stat["neg"] = len(neg)
    from collections import Counter
    stat["labels"] = Counter(p["label"] for p in pos)
    stat["clauses"] = sum(len(rs_clauses(k)) for k in KEYS)
    (RS / out).write_text(json.dumps({"stat": stat, "pos": pos, "neg": neg}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(stat)


if __name__ == "__main__":
    {"board": board, "lora": lora, "build": build}[sys.argv[1]](*sys.argv[2:])
