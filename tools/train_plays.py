r"""
점수판 변화 → 플레이 13종 확률 (안타·홈런·땅볼 아웃까지). 3~7월 학습, 8월 조정, 9~10월 시험.
설명이 없던 흔한 플레이에 '기본 설명'을 붙이기 위한 것 (docs/반복학습/2회_기본플레이.md)

실행:  backend\.venv\Scripts\python.exe -X utf8 tools\train_plays.py
"""
import json
import pickle
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import train_scoreboard as ts  # noqa: E402

CLS = ["strikeout", "walk", "hbp", "double_play", "sac_bunt", "sac_fly", "single", "double", "triple", "home_run", "field_out", "fielders_choice", "error"]
MAP = {"hit_by_pitch": "hbp", "field_error": "error", "triple_play": "double_play"}
ts.K = len(CLS)
Y = lambda rows: np.array([CLS.index(MAP.get(r[13], r[13])) for r in rows])
# 화면에 낼 묶음: 1루타·2루타·3루타는 '안타'로, 야수선택은 아웃으로
GROUP = {"single": "hit", "double": "hit", "triple": "hit", "home_run": "home_run", "field_out": "out", "fielders_choice": "out", "error": "error"}


def main():
    tr, va, te = ts.load({"03", "04", "05", "06", "07"}), ts.load({"08"}), ts.load({"09", "10"})
    X = [ts.onehot(np.array([ts.cats(r) for r in d])) for d in (tr, va, te)]
    y = [Y(d) for d in (tr, va, te)]
    best = min((ts.fit_net(X[0], y[0], X[1], y[1], 48, 1e-5, s, 40) for s in range(3)), key=lambda b: b[0])
    W = best[1]
    p = ts.net_forward(W, X[2])[0]
    res = {"aug_logloss": best[0], "test_logloss": ts.logloss(p, y[2]), "n_test": len(te)}
    groups = ["hit", "home_run", "out", "error"]
    G = np.stack([p[:, [i for i, c in enumerate(CLS) if GROUP.get(c) == g]].sum(1) for g in groups], 1)
    truth = np.array([groups.index(GROUP[CLS[k]]) if CLS[k] in GROUP else -1 for k in y[2]])
    other = p[:, :6].max(1)
    for tau in (0.5, 0.6, 0.7, 0.8):
        show = (G.max(1) >= tau) & (G.max(1) > other)
        k = G.argmax(1)
        res[f"tau{tau}"] = {"보임": int(show.sum()), "맞음": round(float((k == truth)[show].mean()), 4),
                            **{g: f"{int((show & (k == i) & (truth == i)).sum())}/{int((show & (k == i)).sum())} (전체 {int((truth == i).sum())})" for i, g in enumerate(groups)}}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    (ts.OUT / "learn_plays_2026-11-25.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    r = lambda a: [round(float(x), 4) for x in np.ravel(a)]
    data = {"h": W[0].shape[1], "n": len(CLS), "W0": r(W[0]), "b0": r(W[1]), "W1": r(W[2]), "b1": r(W[3])}
    (ts.ROOT / "js/plays_model.js").write_text("/** tools/train_plays.py로 생성 (kbo_playbyplay 2026 정규시즌 3~7월, CC BY 4.0 표시). 직접 고치지 말 것 */\n"
                                               f"const PLAYS_MODEL = {json.dumps({'cls': CLS, **data}, separators=(',', ':'))};\n", encoding="utf-8", newline="\n")


main()
