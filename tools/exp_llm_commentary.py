r"""
실험 1: 해설 문장 이해 — 낱말 규칙 vs 로지스틱 회귀 vs LLM(제로샷·퓨샷) vs 작은 LLM 파인튜닝(LoRA)
  데이터: 실제 중계 하이라이트를 실시간 조건(8초 조각)으로 받아쓴 문장
          개발 12구간(931문장, 정답 102개) + 새 경기 시험 10~14차(663문장, 정답 56개)
  학습:   로지스틱 회귀와 LoRA는 '직접 쓴 문장'(tools/commentary_data.py) + 받아쓰기 오류 흉내로만 학습 → 평가 문장은 학습에 쓰지 않음
  채점:   해설 시각이 정답 -25~+10초 안이면 맞음 (score_listen과 같음). 기본 플레이(안타·아웃·홈런·실책)는 세지 않음

  python -X utf8 tools\exp_llm_commentary.py rules
  python -X utf8 tools\exp_llm_commentary.py logreg
  python -X utf8 tools\exp_llm_commentary.py ollama zero|few
  python -X utf8 tools\exp_llm_commentary.py lora_train
  python -X utf8 tools\exp_llm_commentary.py lora_eval base|tuned
  python -X utf8 tools\exp_llm_commentary.py report
"""
import json
import random
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import commentary_data as cd  # noqa: E402
import score_listen as sl  # noqa: E402
import train_commentary as tc  # noqa: E402

OUT = ROOT / "eval_cache/llm_exp"
OUT.mkdir(parents=True, exist_ok=True)
DEV = list(tc.GAME)
TEST = ["test10", "test11", "test12", "test13", "test14"]
CLS = tc.CLS
BASIC = tc.BASIC
QWEN = ROOT / "data_ext/qwen2.5-1.5b-instruct"
LORA = ROOT / "data_ext/lora_commentary"
LORA_REAL = ROOT / "data_ext/lora_commentary_real"
LORA_DEV = ROOT / "data_ext/lora_commentary_dev"

KO = {"strikeout": "삼진", "walk": "볼넷(고의4구 포함)", "hbp": "몸에 맞는 볼", "sac_bunt": "희생번트", "sac_fly": "희생플라이", "double_play": "병살",
      "infield_fly": "인필드 플라이", "stolen_base": "도루", "wild_pitch": "폭투·포일", "tag_up": "태그업 진루", "force_out": "포스 아웃(선행 주자 아웃)",
      "dropped_third_strike": "낫아웃", "balk": "보크", "home_run": "홈런", "hit": "안타", "out": "땅볼·뜬공 아웃", "inning_end": "이닝 종료(공수교대)", "error": "실책"}


def raw(k):
    p = ROOT / (f"eval_cache/{k}/turbo.json" if k in TEST else f"eval_cache/live_stt/turbo/{k}.json")
    return json.loads(p.read_text(encoding="utf-8"))


def clauses(k):
    return [c for s in raw(k) for c in tc.clauses(s)]


def truth():
    T = {k: v for k, v in sl.truth().items() if k in DEV}
    O = {}
    for n in TEST:
        g = json.loads((ROOT / f"eval_results/{n}_ground_truth.json").read_text(encoding="utf-8"))
        T[n] = [[e["t"], e["type"]] for e in g["events"]]
        O[n] = [[o["t"], o["type"]] for o in g.get("optional", [])]
    return T, O


def score(tr, ev, opt=()):
    used, tp, fp = set(), [], []
    for e in ev:
        j = next((j for j, (t, y) in enumerate(tr) if j not in used and e["type"] in y.split("|") and t - 25 <= e["t"] <= t + 10), None)
        if j is not None:
            used.add(j)
            tp.append(e)
        elif not any(e["type"] in y.split("|") and t - 25 <= e["t"] <= t + 10 for t, y in opt):
            fp.append(e)
    return len(tp), len(fp), len(tr) - len(used)


def detect(F, labels):
    """문장마다 고른 종류 → 장면. 같은 종류 22초, 아무 종류 5초 안이면 다시 내지 않음 (train_commentary.detect_ml과 같음)"""
    log = []
    for s, y in zip(F, labels):
        if y not in CLS or y == "none":
            continue
        if any(e["type"] == y and s["start"] - e["t"] < 22 for e in log) or (log and s["start"] - log[-1]["t"] < 5):
            continue
        log.append({"t": s["start"], "type": y, "basic": y in BASIC, "quote": s["text"]})
    return log


def save(name, events, meta=None):
    (OUT / f"{name}.json").write_text(json.dumps({"events": events, "meta": meta or {}}, ensure_ascii=False), encoding="utf-8")


# ---------------- 방법들 ----------------
def run_rules():
    R = sl.run_js({"x": {k: raw(k) for k in DEV + TEST}}, "{ml:false}")["x"]
    save("rules", R, {"method": "js/commentary.js 낱말 규칙"})


def run_rules_frozen():
    """시험마다 그 시험 직전에 고정한 규칙(태그 testN-frozen)으로 — 그 경기를 보기 전의 규칙. 개발 구간은 test10-frozen"""
    import html, re, subprocess, tempfile
    git = r"C:\Program Files\Git\cmd\git.exe"
    ev = {}
    for tag, ks in [("test10-frozen", DEV + ["test10"])] + [(f"{n}-frozen", [n]) for n in TEST[1:]]:
        code = "\n".join(subprocess.run([git, "show", f"{tag}:js/{f}"], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8") for f in ("rules.js", "commentary.js"))
        feeds = {k: raw(k) for k in ks}
        js = f"""const F={json.dumps(feeds, ensure_ascii=False)};const out={{}};
for(const [k,segs] of Object.entries(F)){{const c=Commentary.create({{ml:false}});
out[k]=segs.flatMap(s=>c.hearAll(s).map(e=>({{t:e.t,type:e.type,basic:!!(RULES[e.type]||{{}}).basic,quote:e.quote}})));}}
document.body.textContent='RESULT'+JSON.stringify(out)+'END';"""
        tmp = Path(tempfile.mkdtemp())
        page = tmp / "p.html"
        page.write_text('<!doctype html><meta charset="utf-8"><body><script>' + (code + js).replace("</script", "<\\/script") + "</script>", encoding="utf-8")
        r = subprocess.run([sl.EDGE, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'prof'}", "--virtual-time-budget=20000", "--dump-dom", page.as_uri()], capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
        m = re.search(r"RESULT(\{.*\})END", html.unescape(r.stdout.decode("utf-8", "replace")), re.S)
        ev |= json.loads(m.group(1))
    save("rules_frozen", ev, {"method": "낱말 규칙(각 시험 직전 고정본)"})


def run_logreg():
    rng = random.Random(0)
    sx, sy = tc.synth(rng)
    import numpy as np
    M = tc.fit(tc.matrix(sx), np.array(sy), None, 20.0)
    ev = {}
    for k in DEV + TEST:
        F = clauses(k)
        P = tc.proba(M, tc.matrix([x["text"] for x in F]))
        lab = [CLS[int(p[1:].argmax()) + 1] if p[1:].max() >= 0.6 else "none" for p in P]
        ev[k] = detect(F, lab)
    save("logreg", ev, {"method": "자모 n-gram + 로지스틱 회귀", "train_n": len(sx), "tau": 0.6})


SYSTEM = (
    "너는 야구 중계 해설을 받아쓴 문장을 읽고, 그 문장이 '지금 막 일어난 플레이의 결과'를 말하는지 판단한다.\n"
    "- 지금 결과를 말하면 그 종류를 고른다.\n"
    "- 지난 타석·시즌 기록·가정('~면')·예측·바람·비유·작전 설명·볼카운트나 주자 상황만 말하는 문장은 none.\n"
    "- 음성 인식 오류로 글자가 틀릴 수 있으니 소리가 비슷한 말은 원래 말로 생각한다.\n"
    "[종류]\n" + "\n".join(f"{k}: {v}" for k, v in KO.items()) + "\nnone: 결과를 말하지 않음"
)


def few_shot():
    rng = random.Random(1)
    lines = []
    for c, ss in cd.POS.items():
        for s in ss[:2]:
            lines.append(f"'{s.format(n=3, m=1, who='김 선수', p='선발 투수')}' → {c}")
    for s in rng.sample(cd.NEG, 14):
        lines.append(f"'{s.format(n=3, m=1, who='김 선수', p='선발 투수')}' → none")
    rng.shuffle(lines)
    return "\n[예시]\n" + "\n".join(lines)


def user_msg(prev, cur):
    return f"[앞 문장] {prev or '(없음)'}\n[판단할 문장] {cur}"


def ollama(system, user, model="qwen2.5vl:7b"):
    schema = {"type": "object", "properties": {"type": {"type": "string", "enum": CLS}}, "required": ["type"]}
    body = {"model": model, "stream": False, "format": schema, "keep_alive": "10m", "options": {"temperature": 0, "num_ctx": 4096},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request("http://localhost:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        out = json.loads(r.read())
    try:
        return json.loads(out["message"]["content"])["type"]
    except Exception:
        return "none"


def ollama_batch(system, prev, sents, model="qwen2.5vl:7b"):
    """문장 여러 개를 한 번에 (호출마다 긴 지시문을 다시 읽는 시간을 줄임). 번호마다 종류 하나"""
    n = len(sents)
    schema = {"type": "object", "properties": {"labels": {"type": "array", "items": {"type": "string", "enum": CLS}, "minItems": n, "maxItems": n}}, "required": ["labels"]}
    user = f"[앞 문장] {prev or '(없음)'}\n[판단할 문장들 — 번호마다 하나씩, 앞뒤 문장은 문맥으로만 참고]\n" + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(sents))
    body = {"model": model, "stream": False, "format": schema, "keep_alive": "10m", "options": {"temperature": 0, "num_ctx": 4096},
            "messages": [{"role": "system", "content": system + "\n답은 문장 수와 같은 개수의 종류 목록(labels)으로 한다."}, {"role": "user", "content": user}]}
    req = urllib.request.Request("http://localhost:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        out = json.loads(r.read())
    try:
        lab = json.loads(out["message"]["content"])["labels"]
    except Exception:
        lab = []
    lab = [x if x in CLS else "none" for x in lab][:n]
    return lab + ["none"] * (n - len(lab))


def run_ollama(kind):
    system = SYSTEM + (few_shot() if kind.startswith("few") else "")
    cache_p = OUT / f"ollama_{kind}_labels.json"
    cache = json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else {}
    ev, secs, n = {}, 0.0, 0
    for k in DEV + TEST:
        F = clauses(k)
        lab = cache.get(k)
        if lab is None or len(lab) != len(F):
            lab = []
            if kind.endswith("1"):  # 한 문장씩 (묶음이 판단을 흐리는지 확인)
                for i, s in enumerate(F):
                    t0 = time.time()
                    lab.append(ollama(system, user_msg(F[i - 1]["text"] if i else "", s["text"])))
                    secs += time.time() - t0
                    n += 1
            else:
                for i in range(0, len(F), 8):
                    t0 = time.time()
                    lab += ollama_batch(system, F[i - 1]["text"] if i else "", [s["text"] for s in F[i:i + 8]])
                    secs += time.time() - t0
                    n += len(F[i:i + 8])
            cache[k] = lab
            cache_p.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            print(k, len(F), flush=True)
        ev[k] = detect(F, lab)
    meta = {"method": f"qwen2.5vl 7B {'퓨샷' if kind.startswith('few') else '제로샷'}{' 한 문장씩' if kind.endswith('1') else ''} (Ollama)"}
    if n:
        meta["sec_per_sentence"] = secs / n
    old = OUT / f"ollama_{kind}.json"
    if not n and old.exists():
        meta = json.loads(old.read_text(encoding="utf-8"))["meta"]
    save(f"ollama_{kind}", ev, meta)


# ---------------- LoRA ----------------
LORA_SYS = "야구 중계 해설 문장이 지금 일어난 플레이의 결과를 말하면 종류를, 아니면 none을 답한다."


def real_negatives():
    """개발 12구간에서 정답(규칙 상황)·점수판 기본 플레이 시각과 먼 문장 = 결과를 말하지 않는 실제 해설 (시험 경기는 쓰지 않음)"""
    T, _ = truth()
    S = tc.silver()
    out = []
    for k in DEV:
        F = clauses(k)
        ev = [t for t, _ in T[k]] + [t for t, _ in S.get(k, [])]
        for i, s in enumerate(F):
            if all(not (t - 20 <= s["start"] <= t + 14) for t in ev):
                out.append((F[i - 1]["text"] if i else "", s["text"]))
    return out


def real_dev_examples():
    """수정본(3차) 학습용 실제 해설 — 개발 12구간만 (시험 10~14차는 쓰지 않음)
    양성: 여러 방법이 낸 장면 중 정답과 종류·시각이 맞은 문장 = 실제로 결과를 말한 문장
    음성: 정답·점수판 기본 플레이와 먼 문장 + 정답과 어긋난(오감지) 문장 중 기본 플레이 근처가 아닌 것"""
    T, _ = truth()
    S = tc.silver()
    pos, neg = {}, {}
    for k in DEV:
        F = clauses(k)
        basic_t = [t for t, _ in S.get(k, [])]
        for name in ("rules_frozen", "logreg", "ollama_few", "qwen15_tuned", "qwen15_tuned_real"):
            p = OUT / f"{name}.json"
            if not p.exists():
                continue
            for e in json.loads(p.read_text(encoding="utf-8"))["events"].get(k, []):
                if e["basic"]:
                    continue
                cand = [i for i, c in enumerate(F) if abs(c["start"] - e["t"]) < 4 and (c["text"] in (e.get("quote") or "") or (e.get("quote") or "#") in c["text"])]
                if not cand:
                    continue
                i = min(cand, key=lambda i: abs(F[i]["start"] - e["t"]))
                key = (F[i - 1]["text"] if i else "", F[i]["text"])
                ok = any(e["type"] in y.split("|") and t - 25 <= e["t"] <= t + 10 for t, y in T[k])
                if ok:
                    pos[key] = e["type"]
                elif all(abs(e["t"] - t) > 15 for t in basic_t):
                    neg.setdefault(key, "none")
        for prev, x in real_negatives_one(k, F, T, S):
            neg.setdefault((prev, x), "none")
    for key in pos:
        neg.pop(key, None)
    return pos, neg


def real_negatives_one(k, F, T, S):
    ev = [t for t, _ in T[k]] + [t for t, _ in S.get(k, [])]
    return [(F[i - 1]["text"] if i else "", s["text"]) for i, s in enumerate(F) if all(not (t - 20 <= s["start"] <= t + 14) for t in ev)]


def lora_data(seed=0, real=False, dev=False):
    rng = random.Random(seed)
    sx, sy = tc.synth(rng)
    fill = lambda s: s.format(n=rng.randint(1, 9), m=rng.randint(0, 9), who=rng.choice(cd.WHO), p=rng.choice(cd.PIT))
    out = []
    for x, y in zip(sx, sy):
        prev = tc.corrupt(fill(rng.choice(cd.NEG)), rng, 0.06) if rng.random() < 0.7 else ""
        out.append((user_msg(prev, x), CLS[y]))
    if real:
        for prev, x in real_negatives() * 2:
            out.append((user_msg(prev, x), "none"))
    if dev:
        pos, neg = real_dev_examples()
        for (prev, x), y in list(pos.items()) * 6:
            out.append((user_msg(prev, x), y))
        for (prev, x), y in list(neg.items()) * 2:
            out.append((user_msg(prev, x), y))
    rng.shuffle(out)
    return out


def lora_train(real=False, dev=False):
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(QWEN)
    model = AutoModelForCausalLM.from_pretrained(QWEN, dtype=torch.bfloat16, device_map="cuda")
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    cfg = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"], task_type="CAUSAL_LM")
    model = get_peft_model(model, cfg)
    data = lora_data(real=real, dev=dev)
    ex = []
    for u, y in data:
        p = tok.apply_chat_template([{"role": "system", "content": LORA_SYS}, {"role": "user", "content": u}], tokenize=False, add_generation_prompt=True)
        a, b = tok(p, add_special_tokens=False)["input_ids"], tok(y + "<|im_end|>", add_special_tokens=False)["input_ids"]
        ex.append((a + b, [-100] * len(a) + b))
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=2e-4)
    BS, EPOCHS = 16, 1
    steps = EPOCHS * (len(ex) + BS - 1) // BS
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 20) * max(0.0, 1 - s / steps))
    model.train()
    t0, step, losses = time.time(), 0, []
    for ep in range(EPOCHS):
        random.Random(ep).shuffle(ex)
        for i in range(0, len(ex), BS):
            b = ex[i:i + BS]
            L = max(len(x) for x, _ in b)
            ids = torch.tensor([x + [tok.pad_token_id] * (L - len(x)) for x, _ in b], device="cuda")
            lab = torch.tensor([y + [-100] * (L - len(y)) for _, y in b], device="cuda")
            att = torch.tensor([[1] * len(x) + [0] * (L - len(x)) for x, _ in b], device="cuda")
            loss = 0.0
            for j in range(0, len(b), 8):  # 8개씩 나눠 계산하고 기울기를 모음 (GPU 8GB에 맞게)
                l = model(input_ids=ids[j:j + 8], attention_mask=att[j:j + 8], labels=lab[j:j + 8]).loss * len(b[j:j + 8]) / len(b)
                l.backward()
                loss += l.item()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step(); sched.step(); opt.zero_grad()
            losses.append(loss); step += 1
            if step % 20 == 0:
                print(f"step {step}/{steps} loss {sum(losses[-20:]) / 20:.4f} {time.time() - t0:.0f}s", flush=True)
    model.save_pretrained(LORA_DEV if dev else LORA_REAL if real else LORA)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    (OUT / f"lora_train{'_dev' if dev else '_real' if real else ''}.json").write_text(json.dumps({"examples": len(ex), "epochs": EPOCHS, "batch": BS, "steps": step, "lr": 2e-4, "lora_r": 16, "lora_alpha": 32,
        "trainable_params": trainable, "total_params": total, "first_loss": sum(losses[:20]) / 20, "last_loss": sum(losses[-20:]) / 20,
        "loss_curve": [sum(losses[i:i + 20]) / len(losses[i:i + 20]) for i in range(0, len(losses), 20)], "minutes": (time.time() - t0) / 60}, ensure_ascii=False, indent=1), encoding="utf-8")


def lora_eval(kind):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(QWEN)
    tok.padding_side = "left"
    model = AutoModelForCausalLM.from_pretrained(QWEN, dtype=torch.bfloat16, device_map="cuda")
    system = LORA_SYS
    if kind in ("tuned", "tuned_real", "tuned_dev"):
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, {"tuned": LORA, "tuned_real": LORA_REAL, "tuned_dev": LORA_DEV}[kind])
    else:
        system = SYSTEM  # 학습 전 모델에는 종류 설명을 함께 줌 (공정하게)
    model.eval()
    ev, evc, secs, n = {}, {}, 0.0, 0
    for k in DEV + TEST:
        F = clauses(k)
        conf = []
        prompts = [tok.apply_chat_template([{"role": "system", "content": system}, {"role": "user", "content": user_msg(F[i - 1]["text"] if i else "", s["text"])}], tokenize=False, add_generation_prompt=True) for i, s in enumerate(F)]
        lab = []
        for i in range(0, len(prompts), 16):
            enc = tok(prompts[i:i + 16], return_tensors="pt", padding=True).to("cuda")
            t0 = time.time()
            with torch.no_grad():
                go = model.generate(**enc, max_new_tokens=8, do_sample=False, pad_token_id=tok.pad_token_id, output_scores=True, return_dict_in_generate=True)
            g = go.sequences
            p0 = torch.softmax(go.scores[0].float(), -1).max(-1).values.tolist()  # 첫 글자 확률 = 모델이 얼마나 확신하는지
            conf += p0
            secs += time.time() - t0
            n += len(prompts[i:i + 16])
            for row in g[:, enc["input_ids"].shape[1]:]:
                s = tok.decode(row, skip_special_tokens=True).strip().split()[0] if tok.decode(row, skip_special_tokens=True).strip() else "none"
                s = s.strip(".,:'\"")
                lab.append(s if s in CLS else next((c for c in CLS if c in s), "none"))
        ev[k] = detect(F, lab)
        evc[k] = detect(F, [y if c >= 0.9 else "none" for y, c in zip(lab, conf)])
        print(k, flush=True)
    save(f"qwen15_{kind}_c90", evc, {"method": "확신 0.9 이상만", "sec_per_sentence": secs / max(1, n)})
    save(f"qwen15_{kind}", ev, {"method": f"Qwen2.5-1.5B {'LoRA 학습 후' if kind != 'base' else '학습 전'}", "sec_per_sentence": secs / max(1, n)})


# ---------------- 결과 ----------------
NAMES = [("rules_frozen", "낱말 규칙(시험 전 고정)"), ("rules", "낱말 규칙(시험 후 수정)"), ("logreg", "로지스틱 회귀"), ("ollama_zero", "LLM 7B 제로샷"), ("ollama_few", "LLM 7B 퓨샷"), ("ollama_few1", "LLM 7B 퓨샷 한 문장씩"), ("qwen15_base", "LLM 1.5B 학습 전"), ("qwen15_tuned", "LLM 1.5B LoRA 학습 후"), ("qwen15_tuned_real", "LLM 1.5B LoRA + 실제 잡담"), ("qwen15_tuned_c90", "LoRA 확신 0.9↑"), ("qwen15_tuned_real_c90", "LoRA+잡담 확신 0.9↑"), ("combo_frozen_lora", "규칙(고정)+LoRA"), ("combo_rules_lora", "규칙(수정)+LoRA"), ("qwen15_tuned_dev", "LoRA 수정본(실제 해설)"), ("qwen15_tuned_dev_c90", "LoRA 수정본 확신 0.9↑"), ("combo_frozen_dev", "규칙(고정)+LoRA 수정본"), ("combo_rules_dev", "규칙(수정)+LoRA 수정본")]


def combine(rule_name, llm_name, out_name):
    """규칙이 먼저, LLM은 규칙이 앞뒤 12초 안에 아무것도 내지 않았을 때만 더함 (같은 종류 22초 안은 생략)"""
    R = json.loads((OUT / f"{rule_name}.json").read_text(encoding="utf-8"))["events"]
    L = json.loads((OUT / f"{llm_name}.json").read_text(encoding="utf-8"))["events"]
    ev = {}
    for k in DEV + TEST:
        log = list(R.get(k, []))
        for e in L.get(k, []):
            if any(abs(e["t"] - r["t"]) < 12 or (r["type"] == e["type"] and abs(e["t"] - r["t"]) < 22) for r in log):
                continue
            log.append(e)
        ev[k] = sorted(log, key=lambda x: x["t"])
    save(out_name, ev, {"method": f"{rule_name} + {llm_name}"})


def report():
    combine("rules_frozen", "qwen15_tuned_c90", "combo_frozen_lora")
    combine("rules", "qwen15_tuned_c90", "combo_rules_lora")
    if (OUT / "qwen15_tuned_dev_c90.json").exists():
        combine("rules_frozen", "qwen15_tuned_dev_c90", "combo_frozen_dev")
        combine("rules", "qwen15_tuned_dev_c90", "combo_rules_dev")
    T, O = truth()
    rows = {}
    for f, name in NAMES:
        p = OUT / f"{f}.json"
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        r = {}
        for grp, ks in (("dev", DEV), ("test", TEST)):
            for skip in (False, True):
                n = [0, 0, 0]
                for k in ks:
                    tr = [x for x in T[k] if not (skip and x[1] == "inning_end")]
                    ev = [e for e in d["events"].get(k, []) if not e["basic"] and not (skip and e["type"] == "inning_end")]
                    a = score(tr, ev, O.get(k, ()))
                    n = [n[i] + a[i] for i in range(3)]
                r[f"{grp}{'_noinn' if skip else ''}"] = {"tp": n[0], "fp": n[1], "fn": n[2], "f1": round(2 * n[0] / max(1, 2 * n[0] + n[1] + n[2]), 3)}
        r["meta"] = d.get("meta", {})
        rows[name] = r
        print(f"{name:16} 개발 {r['dev']['f1']:.3f} {r['dev']['tp']}/{r['dev']['fp']}/{r['dev']['fn']} | 공수교대 제외 {r['dev_noinn']['f1']:.3f} {r['dev_noinn']['tp']}/{r['dev_noinn']['fp']}/{r['dev_noinn']['fn']}"
              f" || 새 경기 {r['test']['f1']:.3f} {r['test']['tp']}/{r['test']['fp']}/{r['test']['fn']} | 공수교대 제외 {r['test_noinn']['f1']:.3f} {r['test_noinn']['tp']}/{r['test_noinn']['fp']}/{r['test_noinn']['fn']}  {r['meta'].get('sec_per_sentence', '')}")
    (OUT / "report.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    a = sys.argv[1]
    {"rules": run_rules, "rules_frozen": run_rules_frozen, "logreg": run_logreg, "report": report, "lora_train": lora_train}.get(a, lambda: None)()
    if a == "ollama":
        run_ollama(sys.argv[2])
    if a == "lora_train_real":
        lora_train(real=True)
    if a == "lora_train_dev":
        lora_train(dev=True)
    if a == "lora_eval":
        lora_eval(sys.argv[2])


# ---------------- 12회 반복: 설정을 바꿔 가며 학습 (반복학습/12회_LLM반복_계획.md) ----------------
def synth_v(rng, cfg):
    import commentary_data2 as cd2
    POS = {k: list(v) for k, v in cd.POS.items()}
    NEG = list(cd.NEG)
    if cfg.get("pos2"):
        for k, v in cd2.POS2.items():
            POS.setdefault(k, []).extend(v)
    if cfg.get("neg2"):
        NEG += cd2.NEG2
    fill = lambda s: s.format(n=rng.randint(1, 9), m=rng.randint(0, 9), who=rng.choice(cd.WHO), p=rng.choice(cd.PIT))
    lv = [0, 0.06, 0.12, 0.2] if cfg.get("noise", 1) == 1 else [0, 0.08, 0.16, 0.25, 0.32]
    out = []
    for c, ss in POS.items():
        for _ in range(160):
            s = fill(rng.choice(ss))
            if rng.random() < 0.35:
                s = fill(rng.choice(NEG)) + ". " + s
            if rng.random() < 0.3:
                s = s + ". " + fill(rng.choice(NEG))
            out.append((tc.corrupt(s, rng, rng.choice(lv)), c))
    for _ in range(int(2200 * cfg.get("negx", 1))):
        s = fill(rng.choice(NEG))
        if rng.random() < 0.4:
            s += ". " + fill(rng.choice(NEG))
        out.append((tc.corrupt(s, rng, rng.choice(lv)), "none"))
    res = []
    for x, y in out:
        prev = tc.corrupt(fill(rng.choice(NEG)), rng, 0.06) if rng.random() < 0.7 else ""
        res.append((user_msg(prev, x), y))
    if cfg.get("silver"):  # 정규시즌 12경기 실제 해설 + 자동 정답(점수판 × 해설 해석). 개발·시험 문장은 없음
        sv = json.loads((ROOT / "eval_cache/rs" / cfg.get("sfile", "silver.json")).read_text(encoding="utf-8"))
        rep = int(cfg.get("srep", 3))
        for it in sv["pos"]:
            if cfg.get("srule") and it["why"] != "pos_rule":
                continue
            res += [(user_msg(it["prev"], it["text"]), it["label"])] * rep
        neg = list(sv["neg"])
        rng.shuffle(neg)
        for it in neg[:int(cfg.get("sneg", 1500))]:
            res.append((user_msg(it["prev"], it["text"]), "none"))
    rng.shuffle(res)
    return res


def lora_train_v(name, cfg):
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(QWEN)
    model = AutoModelForCausalLM.from_pretrained(QWEN, dtype=torch.bfloat16, device_map="cuda")
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    r = int(cfg.get("r", 16))
    model = get_peft_model(model, LoraConfig(r=r, lora_alpha=2 * r, lora_dropout=0.05, target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"], task_type="CAUSAL_LM"))
    data = synth_v(random.Random(int(cfg.get("seed", 0))), cfg)
    ex = []
    for u, y in data:
        p = tok.apply_chat_template([{"role": "system", "content": LORA_SYS}, {"role": "user", "content": u}], tokenize=False, add_generation_prompt=True)
        a, b = tok(p, add_special_tokens=False)["input_ids"], tok(y + "<|im_end|>", add_special_tokens=False)["input_ids"]
        ex.append((a + b, [-100] * len(a) + b))
    BS, EPOCHS = 16, int(cfg.get("epochs", 1))
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=float(cfg.get("lr", 2e-4)))
    steps = EPOCHS * ((len(ex) + BS - 1) // BS)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 20) * max(0.0, 1 - s / steps))
    model.train()
    t0, step, losses = time.time(), 0, []
    for ep in range(EPOCHS):
        random.Random(100 + ep).shuffle(ex)
        for i in range(0, len(ex), BS):
            b = ex[i:i + BS]
            L = max(len(x) for x, _ in b)
            ids = torch.tensor([x + [tok.pad_token_id] * (L - len(x)) for x, _ in b], device="cuda")
            lab = torch.tensor([y + [-100] * (L - len(y)) for _, y in b], device="cuda")
            att = torch.tensor([[1] * len(x) + [0] * (L - len(x)) for x, _ in b], device="cuda")
            loss = 0.0
            mb = int(cfg.get("mb", 4))  # 한 번에 GPU에 올리는 문장 수 (다른 프로그램이 GPU를 쓰면 작게)
            for j in range(0, len(b), mb):
                l = model(input_ids=ids[j:j + mb], attention_mask=att[j:j + mb], labels=lab[j:j + mb]).loss * len(b[j:j + mb]) / len(b)
                l.backward()
                loss += l.item()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step(); sched.step(); opt.zero_grad()
            losses.append(loss); step += 1
            if step % 40 == 0:
                print(f"step {step}/{steps} loss {sum(losses[-40:]) / 40:.4f} {time.time() - t0:.0f}s", flush=True)
    model.save_pretrained(ROOT / f"data_ext/lora_v_{name}")
    (OUT / f"v_{name}_train.json").write_text(json.dumps({"cfg": cfg, "examples": len(ex), "steps": step, "trainable_params": sum(p.numel() for p in model.parameters() if p.requires_grad),
        "first_loss": sum(losses[:20]) / 20, "last_loss": sum(losses[-20:]) / 20, "loss_curve": [sum(losses[i:i + 20]) / len(losses[i:i + 20]) for i in range(0, len(losses), 20)],
        "minutes": (time.time() - t0) / 60}, ensure_ascii=False, indent=1), encoding="utf-8")


def lora_eval_v(name):
    """문장마다 (종류, 확신)을 저장 → 확신 기준은 sweep에서 개발 구간으로 고름"""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(QWEN)
    tok.padding_side = "left"
    model = AutoModelForCausalLM.from_pretrained(QWEN, dtype=torch.bfloat16, device_map="cuda")
    path = LORA if name == "base1" else ROOT / f"data_ext/lora_v_{name}"
    model = PeftModel.from_pretrained(model, path)
    model.eval()
    raw, secs, n = {}, 0.0, 0
    for k in DEV + TEST:
        F = clauses(k)
        prompts = [tok.apply_chat_template([{"role": "system", "content": LORA_SYS}, {"role": "user", "content": user_msg(F[i - 1]["text"] if i else "", s["text"])}], tokenize=False, add_generation_prompt=True) for i, s in enumerate(F)]
        rows = []
        for i in range(0, len(prompts), 16):
            enc = tok(prompts[i:i + 16], return_tensors="pt", padding=True).to("cuda")
            t0 = time.time()
            with torch.no_grad():
                go = model.generate(**enc, max_new_tokens=8, do_sample=False, pad_token_id=tok.pad_token_id, output_scores=True, return_dict_in_generate=True)
            secs += time.time() - t0
            n += len(prompts[i:i + 16])
            p0 = torch.softmax(go.scores[0].float(), -1).max(-1).values.tolist()
            for row, c in zip(go.sequences[:, enc["input_ids"].shape[1]:], p0):
                t = tok.decode(row, skip_special_tokens=True).strip()
                s = t.split()[0].strip(".,:'\"") if t else "none"
                rows.append([s if s in CLS else next((x for x in CLS if x in s), "none"), round(c, 4)])
        raw[k] = rows
    (OUT / f"v_{name}_raw.json").write_text(json.dumps({"raw": raw, "sec_per_sentence": secs / max(1, n)}, ensure_ascii=False), encoding="utf-8")


TAUS_V = [0.5, 0.7, 0.8, 0.9, 0.95, 0.98]


def f1n(n):
    return round(2 * n[0] / max(1, 2 * n[0] + n[1] + n[2]), 3)


def counts(evs, keys, T, O):
    n = [0, 0, 0]
    for k in keys:
        a = score(T[k], [e for e in evs.get(k, []) if not e["basic"]], O.get(k, ()))
        n = [n[i] + a[i] for i in range(3)]
    return n


def combo_events(R, L):
    ev = {}
    for k in R:
        log = list(R[k])
        for e in L.get(k, []):
            if any(abs(e["t"] - r["t"]) < 12 or (r["type"] == e["type"] and abs(e["t"] - r["t"]) < 22) for r in log):
                continue
            log.append(e)
        ev[k] = sorted(log, key=lambda x: x["t"])
    return ev


def sweep(name):
    """개발 구간으로 확신 기준 τ를 고르고(규칙+LoRA 개발 F1 최대), 그 τ의 새 경기 점수를 기록만 함"""
    T, O = truth()
    d = json.loads((OUT / f"v_{name}_raw.json").read_text(encoding="utf-8"))
    R = json.loads((OUT / "rules_frozen.json").read_text(encoding="utf-8"))["events"]
    rows = []
    for tau in TAUS_V:
        L = {k: detect(clauses(k), [y if c >= tau else "none" for y, c in d["raw"][k]]) for k in DEV + TEST}
        C = combo_events(R, L)
        rows.append({"tau": tau, "dev_lora": counts(L, DEV, T, O), "dev_combo": counts(C, DEV, T, O), "test_lora": counts(L, TEST, T, O), "test_combo": counts(C, TEST, T, O)})
    best = max(rows, key=lambda r: (f1n(r["dev_combo"]), f1n(r["dev_lora"])))
    res = {"name": name, "pick_tau": best["tau"], "dev_lora": f1n(best["dev_lora"]), "dev_combo": f1n(best["dev_combo"]), "test_lora": f1n(best["test_lora"]), "test_combo": f1n(best["test_combo"]),
           "counts": best, "all": [{**r, **{f"{k}_f1": f1n(r[k]) for k in ("dev_lora", "dev_combo", "test_lora", "test_combo")}} for r in rows], "sec_per_sentence": d["sec_per_sentence"]}
    (OUT / f"v_{name}_sweep.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{name}: τ={best['tau']} 개발 LoRA {res['dev_lora']} 규칙+LoRA {res['dev_combo']} || 새 경기(기록만) LoRA {res['test_lora']} 규칙+LoRA {res['test_combo']}")


if __name__ == "__main__" and sys.argv[1] in ("lora_v", "eval_v", "sweep"):
    if sys.argv[1] == "lora_v":
        cfg = dict(a.split("=") for a in sys.argv[3:])
        cfg = {k: (float(v) if "." in v else int(v)) if v.replace(".", "").isdigit() else v for k, v in cfg.items()}
        lora_train_v(sys.argv[2], cfg)
    elif sys.argv[1] == "eval_v":
        lora_eval_v(sys.argv[2])
    else:
        sweep(sys.argv[2])


def ensemble(names, out):
    """여러 LoRA의 문장별 답을 투표: 확신 τ 이상인 같은 종류가 k개 이상이면 인정. τ·k는 개발 구간으로 고름"""
    T, O = truth()
    raws = [json.loads((OUT / f"v_{n}_raw.json").read_text(encoding="utf-8"))["raw"] for n in names]
    R = json.loads((OUT / "rules_frozen.json").read_text(encoding="utf-8"))["events"]
    rows = []
    for tau in TAUS_V:
        for kk in range(1, len(names) + 1):
            L = {}
            for k in DEV + TEST:
                lab = []
                for i in range(len(raws[0][k])):
                    votes = {}
                    for r in raws:
                        y, c = r[k][i]
                        if y != "none" and c >= tau:
                            votes[y] = votes.get(y, 0) + 1
                    y = max(votes, key=votes.get) if votes else "none"
                    lab.append(y if votes.get(y, 0) >= kk else "none")
                L[k] = detect(clauses(k), lab)
            C = combo_events(R, L)
            rows.append({"tau": tau, "k": kk, **{f"{a}": f1n(counts(x, ks, T, O)) for a, x, ks in (("dev_lora", L, DEV), ("dev_combo", C, DEV), ("test_lora", L, TEST), ("test_combo", C, TEST))}})
    best = max(rows, key=lambda r: (r["dev_combo"], r["dev_lora"]))
    (OUT / f"v_{out}_sweep.json").write_text(json.dumps({"names": names, "best": best, "all": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{out}({'+'.join(names)}): τ={best['tau']} k={best['k']} 개발 LoRA {best['dev_lora']} 규칙+LoRA {best['dev_combo']} || 새 경기(기록만) LoRA {best['test_lora']} 규칙+LoRA {best['test_combo']}")


if __name__ == "__main__" and sys.argv[1] == "ens":
    ensemble(sys.argv[3:], sys.argv[2])


def class_select(name, tau):
    """규칙에 더하는 LoRA 장면을 종류별로 개발 구간에서 따져, 맞은 것이 틀린 것보다 많은 종류만 쓰게 함"""
    T, O = truth()
    d = json.loads((OUT / f"v_{name}_raw.json").read_text(encoding="utf-8"))["raw"]
    R = json.loads((OUT / "rules_frozen.json").read_text(encoding="utf-8"))["events"]
    L = {k: detect(clauses(k), [y if c >= tau else "none" for y, c in d[k]]) for k in DEV + TEST}
    C = combo_events(R, L)
    added = {}
    for k in DEV:
        rset = {(e["t"], e["type"]) for e in R[k]}
        for e in C[k]:
            if (e["t"], e["type"]) in rset or e["basic"]:
                continue
            ok = any(e["type"] in y.split("|") and t - 25 <= e["t"] <= t + 10 for t, y in T[k])
            a = added.setdefault(e["type"], [0, 0])
            a[0 if ok else 1] += 1
    keep = {c for c, (tp, fp) in added.items() if tp > fp}
    L2 = {k: [e for e in v if e["type"] in keep] for k, v in L.items()}
    C2 = combo_events(R, L2)
    print(name, "τ", tau, "개발에서 더해진 장면(맞음,틀림):", added, "→ 쓰는 종류", sorted(keep))
    print(f"  종류 고른 뒤: 개발 규칙+LoRA {f1n(counts(C2, DEV, T, O))} || 새 경기(기록만) 규칙+LoRA {f1n(counts(C2, TEST, T, O))}")


if __name__ == "__main__" and sys.argv[1] == "classsel":
    class_select(sys.argv[2], float(sys.argv[3]))


def verify(name):
    """작은 LoRA(1.5B)가 규칙에 더하려는 장면을 큰 LLM(7B 퓨샷)이 한 번 더 읽고 같은 종류라고 할 때만 인정. τ는 개발로 고름"""
    T, O = truth()
    d = json.loads((OUT / f"v_{name}_raw.json").read_text(encoding="utf-8"))["raw"]
    R = json.loads((OUT / "rules_frozen.json").read_text(encoding="utf-8"))["events"]
    system = SYSTEM + few_shot()
    cache_p = OUT / f"verify_{name}_cache.json"
    cache = json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else {}
    rows = []
    for tau in [0.5, 0.7, 0.9, 0.95]:
        L = {}
        for k in DEV + TEST:
            F = clauses(k)
            lab = []
            for i, (y, c) in enumerate(d[k]):
                if y == "none" or c < tau or y in BASIC:
                    lab.append("none")
                    continue
                key = f"{k}|{i}"
                if key not in cache:
                    cache[key] = ollama(system, user_msg(F[i - 1]["text"] if i else "", F[i]["text"]))
                lab.append(y if cache[key] == y else "none")
            L[k] = detect(F, lab)
        cache_p.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        C = combo_events(R, L)
        rows.append({"tau": tau, **{a: f1n(counts(x, ks, T, O)) for a, x, ks in (("dev_lora", L, DEV), ("dev_combo", C, DEV), ("test_lora", L, TEST), ("test_combo", C, TEST))}})
        print(rows[-1], flush=True)
    best = max(rows, key=lambda r: (r["dev_combo"], r["dev_lora"]))
    (OUT / f"verify_{name}.json").write_text(json.dumps({"best": best, "all": rows, "calls": len(cache)}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"verify {name}: τ={best['tau']} 개발 LoRA {best['dev_lora']} 규칙+LoRA {best['dev_combo']} || 새 경기(기록만) LoRA {best['test_lora']} 규칙+LoRA {best['test_combo']} (7B 호출 {len(cache)}번)")


if __name__ == "__main__" and sys.argv[1] == "verify":
    verify(sys.argv[2])
