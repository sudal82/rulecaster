r"""점수판 코드가 바뀐 뒤 스텝 다시 만들기: 개발 12구간(score_fusion steps) + 10~12차 시험 구간
  backend\.venv\Scripts\python.exe -X utf8 tools\redump_steps.py"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "backend")]
import gentle  # noqa: E402,F401
from config import ROI_DIR  # noqa: E402
from pipeline.jobs import Job  # noqa: E402
from pipeline.scoreboard import load_roi  # noqa: E402

for n, v in (("test10", "spo1_5to10min"), ("test11", "spo3_5to15min"), ("test12", "po3_5to15min"), ("test13", "po4_5to15min"), ("test14", "po5_5to15min")):
    p = ROOT / f"eval_cache/{n}/steps.json"
    old = json.loads(p.read_text(encoding="utf-8"))
    got = {**old, "steps": [], "k": []}

    class J(Job):
        def publish(self, m):
            if m["type"] == "step":
                got["steps"].append({x: m[x] for x in ("t", "since", "state")})
            elif m["type"] == "kgraphic":
                got["k"].append(m["t"])
    J(ROOT / f"videos/{v}.mp4", None, old["roi"], None, cache=True)._run_frames(load_roi(ROI_DIR / f"{old['roi']}.json"))
    p.write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
    print(n, len(old["steps"]), "→", len(got["steps"]), flush=True)
import score_fusion  # noqa: E402
score_fusion.dump_steps()
print("끝", flush=True)
