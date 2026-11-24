r"""
기록 → 타석 단위 학습표 (점수판에서 읽을 수 있는 값만). 계획: 학습_계획.md

실행:  tools\.venv\Scripts\python.exe -I tools\make_pa_table.py data_ext\kbo_pbp\kbo_pbp_2026.parquet data_ext\kbo_pbp\pa_2026.json
출력 행: [경기, 날짜, 볼, 스트, 아웃, 주자(0~7), 이닝, 점수차, 끝(0/1), 아웃변화, 결과주자(0~7, 끝이면 0), 득점, 정답, 원래 events]
"""
import json
import sys
from pathlib import Path

import pyarrow.parquet as pq

COLS = ["game_pk", "game_date", "inning", "inning_topbot", "at_bat_number", "pitch_number", "batter", "balls", "strikes",
        "outs_when_up", "on_1b", "on_2b", "on_3b", "home_score", "away_score", "events", "post_outs",
        "post_on_1b", "post_on_2b", "post_on_3b", "runs_scored"]
SIX = ["strikeout", "walk", "hit_by_pitch", "double_play", "sac_bunt", "sac_fly"]


def main(src, dst):
    last = {}
    for r in pq.read_table(src, columns=COLS).to_pylist():
        k = (r["game_pk"], r["at_bat_number"])
        if k not in last or r["pitch_number"] > last[k]["pitch_number"]:
            last[k] = r
    out = []
    for r in last.values():
        if r["events"] is None:
            continue
        b0 = sum(1 << i for i in range(3) if r[f"on_{i + 1}b"] is not None)
        b1 = sum(1 << i for i in range(3) if r[f"post_on_{i + 1}b"] is not None)
        end = int(r["post_outs"] == 3)
        do = r["post_outs"] - r["outs_when_up"]
        e = r["events"]
        y = SIX.index(e) if e in SIX else 6
        if e == "strikeout" and (do == 0 or r["batter"] in (r["post_on_1b"], r["post_on_2b"], r["post_on_3b"])):
            y = 6  # 낫아웃 출루
        top = str(r["inning_topbot"]).lower().startswith("t")
        diff = (r["away_score"] - r["home_score"]) * (1 if top else -1)
        out.append([str(r["game_pk"]), str(r["game_date"])[:10], r["balls"], r["strikes"], r["outs_when_up"], b0, r["inning"], diff,
                    end, do, 0 if end else b1, r["runs_scored"], y, e])
    out.sort(key=lambda r: (r[1], r[0]))
    Path(dst).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(len(out), "타석,", len({r[0] for r in out}), "경기;", len({tuple(r[2:6] + r[8:12]) for r in out}), "가지 점수판 변화")
    from collections import Counter
    print(Counter(r[13] for r in out).most_common())
    print("inning_topbot 값", {str(r["inning_topbot"]) for r in list(last.values())[:500]}, "볼/스트 범위", {r[2] for r in out}, {r[3] for r in out})


main(sys.argv[1], sys.argv[2])
