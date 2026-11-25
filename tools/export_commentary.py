r"""
해설 분류기를 12구간 전체 + 직접 쓴 문장으로 학습해 js/commentary_model.js로 저장 (8비트로 줄임)
실행:  python -X utf8 tools\export_commentary.py <τ> <받아쓰기 방식> [방식 ...]
"""
import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402
import train_commentary as tc  # noqa: E402


def main(tau, modes):
    T, S = tc.sl.truth(), tc.silver()
    feeds = {m: tc.load(m) for m in modes}
    W, b = tc.train(feeds, T, S, list(tc.GAME))
    scale = np.abs(W).max(1, keepdims=True) / 127
    q = np.round(W / scale).astype(np.int8)
    data = {"cls": tc.CLS, "dim": tc.DIM, "tau": tau, "scale": [float(x) for x in scale[:, 0]], "b": [round(float(x), 4) for x in b],
            "w": base64.b64encode(q.tobytes()).decode()}
    out = tc.ROOT / "js/commentary_model.js"
    out.write_text("/** tools/export_commentary.py로 생성 — 직접 고치지 말 것 (자모 n-gram 해시 + 로지스틱 회귀) */\nconst COMMENTARY_MODEL = "
                   + json.dumps(data, separators=(",", ":")) + ";\n", encoding="utf-8", newline="\n")
    # JS와 같은지 확인할 예문
    texts = ["볼러시입니다", "도타자 연속 속삼재", "지난 타석에서는 삼진을 당했습니다", "담당 넘었습니다", "지금 팔에 맞았습니다", "헛수잉 3구 3전"]
    M = (q * scale, np.array([round(float(x), 4) for x in b]))
    P = tc.proba(M, tc.matrix(texts))
    (tc.ROOT / "eval_cache/commentary_parity.json").write_text(json.dumps([[t, p.tolist()] for t, p in zip(texts, P)], ensure_ascii=False), encoding="utf-8")
    for t, p in zip(texts, P):
        i = int(p.argmax())
        print(f"{t} → {tc.CLS[i]} {p[i]:.2f}")
    print(out.stat().st_size, "바이트")


main(float(sys.argv[1]), sys.argv[2:])
