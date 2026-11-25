r"""
해설 문장 → 상황 분류기 (반복학습/4회_해설학습_계획.md). 자모 n-gram 해시 + 로지스틱 회귀
  기본 파이썬(sklearn):  python -X utf8 tools\train_commentary.py <평가할 받아쓰기 방식> [학습에 함께 쓸 방식 ...]
"""
import json
import random
import re
import sys
import zlib
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gentle  # noqa: E402,F401
import numpy as np  # noqa: E402
from scipy.sparse import csr_matrix, vstack
from sklearn.linear_model import LogisticRegression

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import commentary_data as cd  # noqa: E402
import score_listen as sl  # noqa: E402

GAME = {"real": "ks4", "heldout": "ks4", "test2": "ks4", "test3": "ks4", "test4": "ks5", "test5": "ks3", "test6": "ks2", "test7": "ks1", "test8": "po1", "test9a": "po2", "test9b": "spo2", "test9c": "wc1"}
CLS = ["none"] + list(cd.POS)
BASIC = {"home_run", "hit", "out", "error"}
DIM = 1 << 13
SINO = "영일이삼사오육칠팔구"


def jamo(t):
    out = []
    for ch in re.sub(r"\d", lambda m: SINO[int(m.group())], t):
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172:
            out.append(chr(0x1100 + c // 588) + chr(0x1161 + c % 588 // 28) + (chr(0x11A7 + c % 28) if c % 28 else ""))
        elif ch.isspace() and out and out[-1] != " ":
            out.append(" ")
    return "".join(out).strip()


def h(s):
    return zlib.crc32(s.encode("utf-8")) % DIM


def feats(text):
    j = " " + jamo(text) + " "
    d = set()
    for n in (3, 4, 5, 6):
        for i in range(len(j) - n + 1):
            d.add(h(j[i:i + n]))
    return d


def matrix(texts):
    ptr, idx, val = [0], [], []
    for t in texts:
        f = sorted(feats(t))
        idx += f
        val += [1 / np.sqrt(max(1, len(f)))] * len(f)
        ptr.append(len(idx))
    return csr_matrix((val, idx, ptr), shape=(len(texts), DIM), dtype=np.float32)


CHO, JUNG, JONG = [chr(0x1100 + i) for i in range(19)], [chr(0x1161 + i) for i in range(21)], [chr(0x11A8 + i) for i in range(27)]


def corrupt(t, rng, p):
    """음성 인식 오류 흉내: 글자 안의 자음·모음을 바꾸거나 글자를 빼거나 띄어쓰기를 바꿈"""
    out = []
    for ch in t:
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172 and rng.random() < p:
            a, b, k = c // 588, c % 588 // 28, c % 28
            r = rng.random()
            if r < 0.3:
                a = rng.randrange(19)
            elif r < 0.6:
                b = rng.randrange(21)
            elif r < 0.85:
                k = rng.choice([0, 1, 4, 8, 16, 17, 21])
            else:
                continue
            ch = chr(0xAC00 + a * 588 + b * 28 + k)
        elif ch == " " and rng.random() < 0.15:
            continue
        out.append(ch)
    return "".join(out)


def synth(rng, n_pos=160, n_neg=2200):
    fill = lambda s: s.format(n=rng.randint(1, 9), m=rng.randint(0, 9), who=rng.choice(cd.WHO), p=rng.choice(cd.PIT))
    X, y = [], []
    for c, ss in cd.POS.items():
        for _ in range(n_pos):
            s = fill(rng.choice(ss))
            if rng.random() < 0.35:
                s = fill(rng.choice(cd.NEG[7:50])) + ". " + s
            if rng.random() < 0.3:
                s = s + ". " + fill(rng.choice(cd.NEG[17:60]))
            X.append(corrupt(s, rng, rng.choice([0, 0.06, 0.12, 0.2])))
            y.append(CLS.index(c))
    for _ in range(n_neg):
        s = fill(rng.choice(cd.NEG))
        if rng.random() < 0.4:
            s += ". " + fill(rng.choice(cd.NEG))
        X.append(corrupt(s, rng, rng.choice([0, 0.06, 0.12, 0.2])))
        y.append(0)
    return X, y


END = re.compile(r"(?:(?<=니다)|(?<=어요)|(?<=아요)|(?<=해요)|(?<=예요)|(?<=에요)|(?<=네요)|(?<=데요)|(?<=거든요)|(?<=까요)|(?<=고요)|(?<=세요)|(?<=군요)|(?<=지요)|(?<=죠)|(?<=[.!?]))\s+")


def clauses(s):
    """js/commentary.js clauses()와 같은 규칙"""
    parts = []
    for p in END.split(s["text"].strip()):
        if parts and len(parts[-1]) < 5:
            parts[-1] += " " + p
        elif p:
            parts.append(p)
    total, dur, done, out = sum(map(len, parts)) or 1, max(0, s.get("end", s["start"]) - s["start"]), 0, []
    for p in parts:
        st = s["start"] + dur * done / total
        done += len(p)
        out.append({**s, "text": p, "start": st, "end": s["start"] + dur * done / total})
    return out


def load(mode):
    f = lambda k: ROOT / "eval_cache/live_stt" / mode / f"{k}.json"
    return {k: [c for s in json.loads(f(k).read_text(encoding="utf-8")) for c in clauses(s)] if f(k).exists() else [] for k in GAME}


def silver():
    """점수판에서 얻은 기본 플레이(안타·홈런·아웃·실책) 시각 — eval_cache/silver.json (없으면 빈 값)"""
    p = ROOT / "eval_cache/silver.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {k: [] for k in GAME}


def fit(X, y, w, C):
    m = LogisticRegression(C=C, max_iter=120, tol=1e-3)
    m.fit(X, y, sample_weight=w)
    P = np.full((len(CLS), DIM), 0, np.float32)
    b = np.full(len(CLS), -20, np.float32)
    P[m.classes_] = m.coef_
    b[m.classes_] = m.intercept_
    return P, b


def proba(M, X):
    z = X @ M[0].T + M[1]
    z = z - z.max(1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(1, keepdims=True)


def bags(feeds, T, S, keys):
    """(구간, 정답) 하나당 후보 문장들. 나머지 문장은 '아님'"""
    out, neg = [], []
    for mode, F in feeds.items():
        for k in keys:
            ev = [(t, y) for t, y in T[k]] + [(t, y) for t, y in S[k]]
            near = set()
            for t, y in ev:
                ids = [i for i, s in enumerate(F[k]) if t - 16 <= s["start"] <= t + 6]
                near |= {i for i, s in enumerate(F[k]) if t - 20 <= s["start"] <= t + 14}
                if ids and y in CLS:
                    out.append((CLS.index(y), [F[k][i]["text"] for i in ids]))
            neg += [s["text"] for i, s in enumerate(F[k]) if i not in near]
    return out, neg


def train(feeds, T, S, keys, seed=0, rounds=4, C=20.0):
    rng = random.Random(seed)
    sx, sy = synth(rng)
    SX = matrix(sx)
    B, neg = bags(feeds, T, S, keys)
    NX = matrix(neg) if neg else csr_matrix((0, DIM), dtype=np.float32)
    BX = [matrix(b) for _, b in B]
    M = fit(vstack([SX, NX]), np.array(sy + [0] * len(neg)), None, C)
    for _ in range(rounds):
        px, py, pw = [], [], []
        for (c, b), X in zip(B, BX):
            p = proba(M, X)
            i = int(p[:, c].argmax())
            if p[i, c] > 0.15:  # 결과를 말하는 문장이 있어 보일 때만
                px.append(X[i])
                py.append(c)
                pw.append(3.0)
        XX = vstack([SX, NX] + px)
        M = fit(XX, np.array(sy + [0] * len(neg) + py), np.array([1.0] * len(sy) + [1.5] * len(neg) + pw), C)
    return M


def detect_ml(M, F, tau):
    """한 문장씩(직전 4초 안 문장과 붙여서) 확률이 τ 이상이면 냄. 같은 종류는 22초 안에 다시 내지 않음"""
    out, log = [], []
    X = matrix([s["text"] for s in F])
    P = proba(M, X)
    for s, p in zip(F, P):
        c = int(p[1:].argmax()) + 1
        if p[c] < tau:
            continue
        y = CLS[c]
        if any(e["type"] == y and s["start"] - e["t"] < 22 for e in log):
            continue
        if log and s["start"] - log[-1]["t"] < 5:
            continue
        e = {"t": s["start"], "type": y, "basic": y in BASIC, "quote": s["text"], "p": float(p[c]), "at": s.get("at")}
        log.append(e)
        out.append(e)
    return out


def merge(rule, ml):
    """화면과 같은 순서(앞으로 나올 문장은 모름): 학습은 앞 12초 안에 낸 것이 없을 때만, 규칙은 같은 종류 22초·다른 종류 5초 안이면 생략"""
    log = []
    for e in sorted([(x["t"], 0, x) for x in rule] + [(x["t"], 1, x) for x in ml], key=lambda z: z[:2]):
        t, is_ml, x = e
        if any(r["type"] == x["type"] and t - r["t"] < 22 for r in log):
            continue
        if is_ml and any(t - r["t"] < 12 for r in log):
            continue
        if not is_ml and any(r.get("p") and t - r["t"] < 5 for r in log):
            continue
        log.append(x)
    return log


def prf(res, T, skip_inning=False):
    n = [0, 0, 0]
    for k, tr in T.items():
        tr = [x for x in tr if not (skip_inning and x[1] == "inning_end")]
        ev = [e for e in res.get(k, []) if not e["basic"] and not (skip_inning and e["type"] == "inning_end")]
        tp, fp, fn = sl.score(tr, ev)
        n = [n[0] + len(tp), n[1] + len(fp), n[2] + len(fn)]
    return n


f1 = lambda n: 2 * n[0] / max(1, 2 * n[0] + n[1] + n[2])
TAUS = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]


def pick_tau(f, T):
    best = (0, 0.9)
    for t in TAUS:
        n = prf(f(t), T, True)
        if n[0] + n[1] and n[0] / (n[0] + n[1]) >= 0.8 and f1(n) > best[0]:
            best = (f1(n), t)
    return best[1]


def main(mode, extra, taus=(0.5, 0.6, 0.7)):
    """경기 하나 빼기. 주 결과는 τ=0.6 (첫 실행에서 학습 경기 안에서 가장 많이 골라진 값), 나머지는 참고"""
    T, S = sl.truth(), silver()
    F = load(mode)
    feeds = {m: load(m) for m in [mode] + extra}
    rule = sl.run_js({"x": F}, "{ml:false}")["x"]
    res = {("학습", t): {} for t in taus} | {("규칙+학습", t): {} for t in taus}
    raw = {}
    for g in sorted(set(GAME.values())):
        M = train(feeds, T, S, [k for k in GAME if GAME[k] != g], rounds=3)
        for k in (k for k in GAME if GAME[k] == g):
            P = proba(M, matrix([x["text"] for x in F[k]]))
            raw[k] = {x["text"]: [CLS[int(p[1:].argmax()) + 1], float(p[1:].max())] for x, p in zip(F[k], P)}
            for t in taus:
                d = detect_ml(M, F[k], t)
                res["학습", t][k] = d
                res["규칙+학습", t][k] = merge(rule[k], d)
        print(g, flush=True)
    res["규칙", 0] = rule
    for (n, t), r in sorted(res.items(), key=lambda x: str(x[0])):
        a, b = prf(r, T), prf(r, T, True)
        print(f"{n} τ{t:<4} 전체 {f1(a):.3f} {a} | 공수교대 제외 {f1(b):.3f} {b} 정밀도 {b[0] / max(1, b[0] + b[1]):.2f}")
    json.dump(raw, open(ROOT / f"eval_cache/ml_logo_{mode}.json", "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({f"{n}@{t}": r for (n, t), r in res.items()}, open(ROOT / f"eval_cache/commentary_logo_{mode}.json", "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
