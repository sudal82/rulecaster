r"""
실험 2: 입문자 질문 → 맞는 규칙 카드 고르기 + 답변
  질문: eval_results/qa_questions.json (40개, 실행 전 작성·커밋)
  방법: ① 키워드 일치(js/listen.js와 같은 규칙) ② LLM이 카드 고르기(qwen2.5vl 7B) ③ LLM 1.5B LoRA 없이(참고)
  답변: LLM 단독 답변 vs LLM + 카드 문장 + 규칙서 검색(RAG) 답변 → 사람이 읽고 채점할 수 있게 저장
  python -X utf8 tools\exp_llm_qa.py route
  python -X utf8 tools\exp_llm_qa.py answer
"""
import html
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "backend"))
import exp_llm_commentary as ex  # noqa: E402
import score_listen as sl  # noqa: E402

OUT = ex.OUT
Q = json.loads((ROOT / "eval_results/qa_questions.json").read_text(encoding="utf-8"))["questions"]


def cards_py():
    """Edge 없이 rules.js·glossary.js에서 카드 id·이름·근거·입문자 설명을 읽음"""
    out = {}
    for f in ("rules.js", "glossary.js"):
        t = (ROOT / "js" / f).read_text(encoding="utf-8")
        ids = [(m.group(1), m.start()) for m in re.finditer(r"\n  (\w+): \{", t)]
        for n, (k, st) in enumerate(ids):
            body = t[st:ids[n + 1][1] if n + 1 < len(ids) else len(t)]
            g = lambda key: (re.search(key + r':\s*"((?:[^"\\]|\\.)*)"', body) or [None, ""])[1]
            lst = lambda key: re.findall(r'"([^"]*)"', (re.search(key + r":\s*\[(.*?)\]", body, re.S) or [None, ""])[1])
            out[k] = {"name": g("name"), "ref": g("ref"), "keywords": lst("keywords"), "ask": lst("ask"), "detail": g("detail")}
    return out


def cards():
    code = "\n".join((ROOT / "js" / f).read_text(encoding="utf-8") for f in ("rules.js", "glossary.js"))
    js = """const C={...RULES,...GLOSSARY};const out={};for(const [k,r] of Object.entries(C)){out[k]={name:r.name,ref:r.ref,keywords:r.keywords||[],ask:r.ask||[],detail:r.detail||(r.beginner||{}).detail||''};}
document.body.textContent='RESULT'+JSON.stringify(out)+'END';"""
    tmp = Path(tempfile.mkdtemp())
    page = tmp / "p.html"
    page.write_text('<!doctype html><meta charset="utf-8"><body><script>' + code + js + "</script>", encoding="utf-8")
    try:
        r = subprocess.run([sl.EDGE, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'prof'}", "--virtual-time-budget=5000", "--dump-dom", page.as_uri()], capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
        return json.loads(re.search(r"RESULT(\{.*\})END", html.unescape(r.stdout.decode("utf-8", "replace")), re.S).group(1))
    except Exception:
        return cards_py()


def keyword(q, C):
    flat, best, pick = q.replace(" ", ""), 0, None
    for k, r in C.items():
        for w in [r["name"].split(" ")[0].split("(")[0], *r["keywords"], *r["ask"]]:
            if w and w.replace(" ", "") in flat and len(w) > best:
                best, pick = len(w), k
    return pick


ROUTE_SYS = "야구 입문자의 질문을 읽고, 답이 들어 있을 규칙 카드 하나를 고른다. 카드 목록에 있는 id만 쓴다. 맞는 카드가 없으면 none."


def llm_route(q, C):
    ids = list(C)
    schema = {"type": "object", "properties": {"id": {"type": "string", "enum": ids + ["none"]}}, "required": ["id"]}
    listing = "\n".join(f"- {k}: {r['name']} — {r['detail'][:60]}" for k, r in C.items())
    body = {"model": "qwen2.5vl:7b", "stream": False, "format": schema, "keep_alive": "10m", "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "system", "content": ROUTE_SYS}, {"role": "user", "content": f"[카드 목록]\n{listing}\n[질문] {q}"}]}
    import urllib.request
    req = urllib.request.Request("http://localhost:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        out = json.loads(r.read())
    try:
        return json.loads(out["message"]["content"])["id"]
    except Exception:
        return "none"


def route():
    C = cards()
    rows, res = [], {}
    for name, f in (("키워드 일치", lambda q: keyword(q, C)), ("LLM 카드 고르기", lambda q: llm_route(q, C))):
        hit = {"term": [0, 0], "para": [0, 0]}
        secs = 0.0
        for it in Q:
            t0 = time.time()
            p = f(it["q"])
            secs += time.time() - t0
            ok = p in it["gold"]
            hit[it["kind"]][0] += ok
            hit[it["kind"]][1] += 1
            rows.append({"method": name, "q": it["q"], "kind": it["kind"], "gold": it["gold"], "pred": p, "ok": ok})
        res[name] = {"term": hit["term"], "para": hit["para"], "all": [hit["term"][0] + hit["para"][0], len(Q)], "sec_per_q": secs / len(Q)}
        print(name, res[name], flush=True)
    (OUT / "qa_route.json").write_text(json.dumps({"summary": res, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")


ANS_SYS = "야구 입문자의 질문에 한국어로 2~3문장으로 답한다. 공식야구규칙에 맞게 설명한다."
ANS_RAG = "야구 입문자의 질문에 한국어로 2~3문장으로 답한다. 반드시 아래 [규칙 카드]와 [규칙서 발췌]에 있는 내용만 근거로 쓰고, 없는 내용은 지어내지 않는다."


def chat(system, user):
    import urllib.request
    body = {"model": "qwen2.5vl:7b", "stream": False, "keep_alive": "10m", "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 300, "repeat_penalty": 1.15},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request("http://localhost:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read())["message"]["content"].strip()
    except Exception as e:
        return f"(응답 실패: {type(e).__name__})"


def answer():
    from pipeline.rag import RuleIndex
    idx = RuleIndex(ROOT / "data_ext/kbo_rules")
    C = cards()
    route_rows = {r["q"]: r["pred"] for r in json.loads((OUT / "qa_route.json").read_text(encoding="utf-8"))["rows"] if r["method"] == "LLM 카드 고르기"}
    out = []
    for it in Q:
        q = it["q"]
        a1 = chat(ANS_SYS, q)
        cid = route_rows.get(q)
        parts = []
        if cid in C:
            parts.append(f"[규칙 카드: {C[cid]['name']} / {C[cid]['ref']}] {C[cid]['detail']}")
        for c in idx.search(q, k=2):
            parts.append(f"[규칙서 발췌: {c['source']}] {c['text'][:500]}")
        a2 = chat(ANS_RAG, "\n".join(parts) + f"\n[질문] {q}")
        out.append({"q": q, "gold": it["gold"], "card": cid, "llm_only": a1, "llm_rag": a2})
        print(len(out), flush=True)
    (OUT / "qa_answers.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    {"route": route, "answer": answer}[sys.argv[1]]()
