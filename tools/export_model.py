r"""학습한 신경망 → js/learned.js (엔진에서 opts.learned로 켬). 실행: backend\.venv\Scripts\python.exe -X utf8 -I tools\export_model.py"""
import json
import pickle
import numpy as np
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
z = pickle.loads((ROOT / "data_ext/kbo_pbp/model_2026.pkl").read_bytes())
assert z["pick"] == "N"
(W,) = z["best"]["N"]["model"]
r = lambda a: [round(float(x), 4) for x in np.ravel(a)]
data = {"d": W[0].shape[0], "h": W[0].shape[1], "W0": r(W[0]), "b0": r(W[1]), "W1": r(W[2]), "b1": r(W[3]), "tau": z["tau"]}
js = """/**
 * 기록에서 배운 스코어보드 변화 → 규칙 확률 (tools/train_scoreboard.py → tools/export_model.py로 생성, 직접 고치지 말 것)
 * 학습 자료: kbo_playbyplay 2026 정규시즌 3~7월 (CC BY 4.0 표시, huggingface.co/datasets/slothman3878/kbo_playbyplay)
 */
const Learned = (() => {
  const M = __M__;
  const SIX = ["strikeout", "walk", "hbp", "double_play", "sac_bunt", "sac_fly"];
  const SIZES = [12, 3, 8, 9, 8, 5, 4, 5];
  const mask = (b) => b.reduce((a, v, i) => a + (v ? 1 << i : 0), 0);
  const cnt = (b) => b.filter(Boolean).length;
  const total = (s) => s.score.away + s.score.home;
  function forward(c) {
    const h = M.b0.slice();
    let off = 0;
    c.forEach((v, j) => {
      const row = (off + v) * M.h;
      for (let k = 0; k < M.h; k++) h[k] += M.W0[row + k];
      off += SIZES[j];
    });
    const z = M.b1.slice();
    for (let k = 0; k < M.h; k++) if (h[k] > 0) for (let o = 0; o < 7; o++) z[o] += h[k] * M.W1[k * 7 + o];
    const mx = Math.max(...z), e = z.map((x) => Math.exp(x - mx)), s = e.reduce((a, b) => a + b, 0);
    return e.map((x) => x / s);
  }
  /** 같은 반 이닝에서 타석이 '정확히 하나' 끝난 변화일 때만 확률을 줌 (편집으로 합쳐지거나 점수 그래픽이 늦으면 null → 기존 점수) */
  function cats(p, c) {
    if (c.inning !== p.inning || c.half !== p.half) return null;
    const dout = c.outs - p.outs, runs = total(c) - total(p);
    if (dout < 0 || runs < 0 || c.outs > 2 || cnt(c.bases) + runs + dout !== cnt(p.bases) + 1) return null;
    const diff = (p.score.away - p.score.home) * (p.half === "top" ? 1 : -1);
    const inn = p.inning <= 3 ? 0 : p.inning <= 6 ? 1 : p.inning <= 9 ? 2 : 3;
    const df = diff <= -4 ? 0 : diff <= -2 ? 1 : diff <= 1 ? 2 : diff <= 3 ? 3 : 4;
    const b = Math.min(p.balls, 3), s = Math.min(p.strikes, 2);
    return [b * 3 + s, p.outs, mask(p.bases), mask(c.bases), Math.min(dout, 3), Math.min(runs, 4), inn, df];
  }
  function probs(p, c) {
    const x = cats(p, c);
    if (!x) return null;
    const y = forward(x);
    return Object.fromEntries(SIX.map((id, i) => [id, y[i]]));
  }
  return { probs, cats, SIZES, SIX, TAU: M.tau, forward };
})();
"""
(ROOT / "js/learned.js").write_text(js.replace("__M__", json.dumps(data, separators=(",", ":"))), encoding="utf-8", newline="\n")
