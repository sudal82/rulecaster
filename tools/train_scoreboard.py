r"""
점수판 변화 → 규칙 확률 학습 (계획: 학습_계획.md). numpy만 사용

  학습·선택:  backend\.venv\Scripts\python.exe -X utf8 -I tools\train_scoreboard.py train   (3~8월만 읽음)
  시험:       backend\.venv\Scripts\python.exe -X utf8 -I tools\train_scoreboard.py test    (9~10월, 선택이 끝난 뒤 한 번)
"""
import json
import pickle
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
D = ROOT / "data_ext" / "kbo_pbp"
OUT = ROOT / "eval_results"
SIX = ["strikeout", "walk", "hbp", "double_play", "sac_bunt", "sac_fly"]
K = 7
EPS = 1e-6


def load(months):
    rows = json.loads((D / "pa_2026.json").read_text(encoding="utf-8"))
    return [r for r in rows if r[1][5:7] in months]


def trans(r):
    return tuple(r[2:6] + r[8:12])


Y = lambda rows: np.array([r[12] for r in rows])

# ---------- 엔진(E)과 점수만 바꾼 엔진(C) ----------
ENG = {tuple(t): (np.array(c), ev) for t, c, ev in json.loads((D / "engine_scores.json").read_text(encoding="utf-8"))}


def engine_conf(rows):
    return np.array([ENG[trans(r)][0] for r in rows])


def engine_caption(rows):
    return np.array([SIX.index(ENG[trans(r)][1]) if ENG[trans(r)][1] in SIX else -1 for r in rows])


def fit_c(rows):
    """(종류, 엔진 점수) 묶음마다 학습 기간의 실제 비율"""
    c, y = engine_conf(rows), Y(rows)
    tab = {}
    for j in range(6):
        for v in np.unique(c[:, j]):
            if v > 0:
                m = c[:, j] == v
                tab[(j, float(v))] = ((y[m] == j).sum() + 1) / (m.sum() + 2)
    return tab


def pred_c(tab, rows):
    c = engine_conf(rows)
    p = np.zeros((len(rows), 6))
    for (j, v), q in tab.items():
        p[c[:, j] == v, j] = q
    return p


# ---------- T: 비율표 ----------
def forced(r):
    b0, b1, dout, runs, end = r[5], r[10], r[9], r[11], r[8]
    f, fr = b0, 0
    for i in range(3):
        if not f >> i & 1:
            f |= 1 << i
            break
    else:
        fr = 1
    return int(not end and dout == 0 and b1 == f and runs == fr)


def keys_t(r):
    b, s, o, b0, end, dout, b1, runs = trans(r)
    shape = (int(s == 2), int(b == 3), end, dout, forced(r), int(b0 == b1), min(runs, 1), int(bool(b0 & 4) and not b1 & 4))
    return [(b, s, o, b0, end, dout, b1, runs), (int(s == 2), int(b == 3), o, b0, end, dout, b1, min(runs, 2)), shape, ()]


def fit_t(rows, k):
    cnt = [defaultdict(lambda: np.zeros(K)) for _ in range(4)]
    for r in rows:
        for lv, key in enumerate(keys_t(r)):
            cnt[lv][key][r[12]] += 1
    return {"k": k, "cnt": [dict(c) for c in cnt]}


def pred_t(m, rows):
    memo = {}

    def one(r):
        ks = keys_t(r)
        if ks[0] not in memo:
            p = np.ones(K) / K
            for lv in (3, 2, 1, 0):
                n = m["cnt"][lv].get(ks[lv])
                if n is not None:
                    p = (n + m["k"] * p) / (n.sum() + m["k"])
            memo[ks[0]] = p
        return memo[ks[0]]

    return np.array([one(r) for r in rows])


# ---------- S·N: 특징 ----------
def cats(r):
    b, s, o, b0, end, dout, b1, runs = trans(r)
    inn = 0 if r[6] <= 3 else 1 if r[6] <= 6 else 2 if r[6] <= 9 else 3
    df = 0 if r[7] <= -4 else 1 if r[7] <= -2 else 2 if r[7] <= 1 else 3 if r[7] <= 3 else 4
    return [b * 3 + s, o, b0, 8 if end else b1, min(dout, 3) + 4 * end, min(runs, 4), inn, df]


SIZES = [12, 3, 8, 9, 8, 5, 4, 5]
OFF = np.cumsum([0] + SIZES)[:-1]


def onehot(C):
    X = np.zeros((len(C), sum(SIZES)), np.float32)
    for j, o in enumerate(OFF):
        X[np.arange(len(C)), o + C[:, j]] = 1
    return X


PAIRS = list(combinations(range(6), 2)) + [(6, 2), (6, 4), (7, 2), (7, 4), (7, 6), (6, 0), (7, 0)]


def crossed(C):
    parts = [onehot(C)]
    for a, b in PAIRS:
        X = np.zeros((len(C), SIZES[a] * SIZES[b]), np.float32)
        X[np.arange(len(C)), C[:, a] * SIZES[b] + C[:, b]] = 1
        parts.append(X)
    return np.concatenate(parts, 1)


def softmax(z):
    z = z - z.max(1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(1, keepdims=True)


def net_forward(W, X):
    if len(W) == 2:
        return softmax(X @ W[0] + W[1]), None
    h = np.maximum(0, X @ W[0] + W[1])
    return softmax(h @ W[2] + W[3]), h


def fit_net(X, y, Xv, yv, hidden, l2, seed, epochs, lr=3e-3, bs=512):
    """hidden=0이면 로지스틱 회귀. 조정(8월) 로그 손실이 가장 작았던 때의 값을 돌려줌"""
    rng = np.random.default_rng(seed)
    n, d = X.shape
    if hidden:
        W = [rng.normal(0, np.sqrt(2 / 8), (d, hidden)) * 0.5, np.zeros(hidden), rng.normal(0, 1 / np.sqrt(hidden), (hidden, K)), np.zeros(K)]
    else:
        W = [np.zeros((d, K)), np.zeros(K)]
    W = [w.astype(np.float32) for w in W]
    M, V = [np.zeros_like(w) for w in W], [np.zeros_like(w) for w in W]
    T = np.eye(K, dtype=np.float32)[y]
    best, step = (9e9, None, 0), 0
    for ep in range(epochs):
        for idx in np.array_split(rng.permutation(n), n // bs):
            x, t = X[idx], T[idx]
            p, h = net_forward(W, x)
            g = (p - t) / len(idx)
            if hidden:
                gh = (g @ W[2].T) * (h > 0)
                G = [x.T @ gh + l2 * W[0], gh.sum(0), h.T @ g + l2 * W[2], g.sum(0)]
            else:
                G = [x.T @ g + l2 * W[0], g.sum(0)]
            step += 1
            for i, gi in enumerate(G):
                M[i] = 0.9 * M[i] + 0.1 * gi
                V[i] = 0.999 * V[i] + 0.001 * gi * gi
                W[i] = W[i] - lr * (1 - ep / epochs * 0.9) * (M[i] / (1 - 0.9 ** step)) / (np.sqrt(V[i] / (1 - 0.999 ** step)) + 1e-8)
        ll = logloss(net_forward(W, Xv)[0], yv)
        if ll < best[0]:
            best = (ll, [w.copy() for w in W], ep + 1)
    return best


# ---------- 지표 ----------
def logloss(p, y):
    return float(-np.log(np.clip(p[np.arange(len(y)), y], EPS, 1)).mean())


def brier_rows(p6, y):
    """행마다 6종 제곱 오차의 합"""
    t = np.zeros((len(y), 6))
    m = y < 6
    t[np.where(m)[0], y[m]] = 1
    return ((p6 - t) ** 2).sum(1)


def captions(p6, tau):
    k = p6.argmax(1)
    return np.where(p6.max(1) >= tau, k, -1)


def counts(cap, y):
    tp = (cap == y) & (cap >= 0)
    return tp, (cap >= 0) & ~tp, (y < 6) & ~tp


def f1(cap, y):
    tp, fp, fn = (x.sum() for x in counts(cap, y))
    return {"tp": int(tp), "fp": int(fp), "fn": int(fn), "p": round(tp / max(1, tp + fp), 4), "r": round(tp / max(1, tp + fn), 4), "f1": round(2 * tp / max(1, 2 * tp + fp + fn), 4)}


def per_class(cap, y):
    return {SIX[j]: {"정답": int((y == j).sum()), "자막": int((cap == j).sum()), "맞음": int(((cap == j) & (y == j)).sum()),
                     "f1": round(2 * ((cap == j) & (y == j)).sum() / max(1, (cap == j).sum() + (y == j).sum()), 4)} for j in range(6)}


def ece(p6, y, bins=10):
    """점수를 낸 경우(>0.05)만, 6종을 합쳐서"""
    q, t = p6.ravel(), (y[:, None] == np.arange(6)).ravel()
    m = q > 0.05
    q, t = q[m], t[m]
    b = np.minimum((q * bins).astype(int), bins - 1)
    return round(float(sum(abs(q[b == i].mean() - t[b == i].mean()) * (b == i).mean() for i in range(bins) if (b == i).any())), 4)


TAUS = [round(x, 2) for x in np.arange(0.2, 0.81, 0.02)] + [0.6]


def best_tau(p6, y):
    return max(sorted(set(TAUS)), key=lambda t: f1(captions(p6, t), y)["f1"])


def predict(m, rows):
    if m["kind"] == "T":
        return pred_t(m["model"], rows)
    C = np.array([cats(r) for r in rows])
    X = onehot(C) if m["kind"] == "N" else crossed(C)
    return np.mean([net_forward(W, X)[0] for W in m["model"]], 0)


# ---------- 실행 ----------
def train():
    tr, va = load({"03", "04", "05", "06", "07"}), load({"08"})
    y, yv = Y(tr), Y(va)
    print(len(tr), "학습", len(va), "조정")
    log, best = [], {}

    def note(kind, setting, ll, model):
        log.append({"kind": kind, "setting": setting, "aug_logloss": round(ll, 5)})
        print(kind, setting, round(ll, 5), flush=True)
        if kind not in best or ll < best[kind]["ll"]:
            best[kind] = {"kind": kind, "setting": setting, "ll": ll, "model": model}

    for k in (1, 3, 10, 30, 100):
        m = fit_t(tr, k)
        note("T", f"k={k}", logloss(pred_t(m, va), yv), m)
    C, Cv = np.array([cats(r) for r in tr]), np.array([cats(r) for r in va])
    X, Xv = crossed(C), crossed(Cv)
    for l2 in (1e-5, 1e-4, 1e-3):
        ll, W, ep = fit_net(X, y, Xv, yv, 0, l2, 0, 25, lr=1e-2)
        note("S", f"l2={l2} epoch={ep}", ll, [W])
    X, Xv = onehot(C), onehot(Cv)
    for hidden in (16, 48):
        for l2 in (1e-5, 1e-4):
            runs = [fit_net(X, y, Xv, yv, hidden, l2, s, 40) for s in range(3)]
            i = min(range(3), key=lambda i: runs[i][0])
            note("N", f"hidden={hidden} l2={l2} epoch={runs[i][2]} seed={i}", runs[i][0], [runs[i][1]])
    pick = min(best.values(), key=lambda b: b["ll"])
    p = predict(pick, va)[:, :6]
    tau = best_tau(p, yv)
    ctab = fit_c(tr)
    pc = pred_c(ctab, va)
    tau_c = best_tau(pc, yv)
    aug = {"E": f1(engine_caption(va), yv), "C@0.6": f1(captions(pc, 0.6), yv), "C@τ": f1(captions(pc, tau_c), yv),
           "학습@0.6": f1(captions(p, 0.6), yv), "학습@τ": f1(captions(p, tau), yv),
           "best_per_kind": {k: {"setting": b["setting"], "aug_logloss": round(b["ll"], 5)} for k, b in best.items()}}
    (D / "model_2026.pkl").write_bytes(pickle.dumps({"best": best, "pick": pick["kind"], "tau": tau, "ctab": ctab, "tau_c": tau_c}))
    res = {"split": {"train": "3~7월", "tune": "8월", "n_train": len(tr), "n_tune": len(va)}, "tried": log, "picked": pick["kind"], "setting": pick["setting"],
           "tau": tau, "tau_c": tau_c, "ctab": {f"{SIX[j]} {v}": round(float(q), 4) for (j, v), q in ctab.items()}, "aug": aug}
    (OUT / "learn_select_2026-11-25.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("picked", "setting", "tau", "tau_c", "ctab", "aug")}, ensure_ascii=False, indent=1))


def test():
    te = load({"09", "10"})
    y = Y(te)
    z = pickle.loads((D / "model_2026.pkl").read_bytes())
    pick = z["best"][z["pick"]]
    P = {"E": np.array(engine_conf(te)), "C": pred_c(z["ctab"], te), "학습": predict(pick, te)[:, :6]}
    cap = {"E@0.6": engine_caption(te), "C@0.6": captions(P["C"], 0.6), "C@τ": captions(P["C"], z["tau_c"]),
           "학습@0.6": captions(P["학습"], 0.6), "학습@τ": captions(P["학습"], z["tau"])}
    br = {k: brier_rows(p, y) for k, p in P.items()}
    games = np.array([r[0] for r in te])
    ids = {g: np.where(games == g)[0] for g in np.unique(games)}
    names = list(ids)
    gb = {k: np.array([[v[ids[g]].sum(), len(ids[g])] for g in names]) for k, v in br.items()}
    gc = {k: np.array([[x[ids[g]].sum() for x in counts(c, y)] for g in names]) for k, c in cap.items()}
    rng = np.random.default_rng(0)
    F = lambda a: 2 * a[0] / (2 * a[0] + a[1] + a[2])
    dif = defaultdict(list)
    for _ in range(1000):
        s = rng.integers(0, len(names), len(names))
        B = {k: (lambda a: a[0] / a[1])(v[s].sum(0)) for k, v in gb.items()}
        G = {k: F(v[s].sum(0)) for k, v in gc.items()}
        dif["Brier 학습-E"].append(B["학습"] - B["E"]); dif["Brier C-E"].append(B["C"] - B["E"]); dif["Brier 학습-C"].append(B["학습"] - B["C"])
        for k in ("C@0.6", "C@τ", "학습@0.6", "학습@τ"):
            dif[f"F1 {k}-E"].append(G[k] - G["E@0.6"])
        dif["F1 학습@τ-C@τ"].append(G["학습@τ"] - G["C@τ"])
    other = {k: round(logloss(predict(b, te), y), 5) for k, b in z["best"].items()}
    res = {"n": len(te), "games": len(names), "picked": z["pick"], "setting": pick["setting"], "tau": z["tau"], "tau_c": z["tau_c"],
           "brier": {k: round(float(v.mean()), 5) for k, v in br.items()}, "ece": {k: ece(p, y) for k, p in P.items()},
           "f1": {k: f1(c, y) for k, c in cap.items()}, "per_class": {k: per_class(cap[k], y) for k in cap},
           "diff_95": {k: [round(float(np.mean(v)), 5), *np.round(np.percentile(v, [2.5, 97.5]), 5).tolist()] for k, v in dif.items()},
           "logloss_by_kind": other}
    (OUT / "learn_test_2026-11-25.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    {"train": train, "test": test}[sys.argv[1]]()
