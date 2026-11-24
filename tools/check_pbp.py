"""
문자중계 기록(kbo_pbp)을 라벨로 쓸 수 있는지 검사 — 영상 없이 기록만으로

  1) 기록 자체의 앞뒤가 맞는가 (아웃·주자·점수가 타석 사이에서 이어지는가)
  2) '아웃 + 득점 + 주자 수 = 끝난 타석 수' 공식이 맞는가 → 점수판만으로 타석 번호를 정할 수 있는가
  3) 룰카드 10종 라벨을 계산할 수 있는가, 개수는 몇 개인가
  4) 스코어보드 변화만 봤을 때 규칙이 얼마나 갈리는가 (규칙 엔진의 한계)

실행:  tools\\.venv\\Scripts\\python.exe -I tools\\check_pbp.py data_ext\\kbo_pbp\\kbo_pbp_2026.parquet
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow.parquet as pq

COLS = [
    "game_pk", "inning", "inning_topbot", "at_bat_number", "pitch_number", "batter", "balls", "strikes", "pitch_result",
    "outs_when_up", "on_1b", "on_2b", "on_3b", "home_score", "away_score", "events", "post_outs", "post_on_1b",
    "post_on_2b", "post_on_3b", "post_home_score", "post_away_score", "runs_scored",
]


def load(path):
    games = defaultdict(lambda: defaultdict(list))
    rows = pq.read_table(path, columns=COLS).to_pylist()
    for r in rows:
        games[r["game_pk"]][r["at_bat_number"]].append(r)
    out = {}
    for g, pas in games.items():
        out[g] = []
        for n in sorted(pas):
            ps = sorted(pas[n], key=lambda r: r["pitch_number"])
            out[g].append({
                "n": n, "inning": ps[0]["inning"], "half": ps[0]["inning_topbot"], "pitches": ps, "events": ps[-1]["events"],
                "batter": ps[-1]["batter"], "outs": ps[0]["outs_when_up"], "bases": tuple(ps[0][f"on_{b}b"] for b in (1, 2, 3)),
                "score": ps[0]["home_score"] + ps[0]["away_score"], "post_outs": ps[-1]["post_outs"],
                "post_bases": tuple(ps[-1][f"post_on_{b}b"] for b in (1, 2, 3)),
                "post_score": ps[-1]["post_home_score"] + ps[-1]["post_away_score"],
                "runs": ps[-1]["runs_scored"], "last": ps[-1],
                "const": len({(p["events"], p["outs_when_up"], p["post_outs"], p["batter"]) for p in ps}) == 1,
            })
    return rows, out


occ = lambda b: tuple(x is not None for x in b)
pct = lambda a, b: f"{a}/{b} ({100 * a / b:.2f}%)" if b else "0/0"


def main(path):
    rows, games = load(path)
    R = {"file": Path(path).name, "games": len(games), "pitches": len(rows)}
    keys = Counter((r["game_pk"], r["at_bat_number"], r["pitch_number"]) for r in rows)
    R["duplicate_pitch_keys"] = sum(v > 1 for v in keys.values())
    pas = [(g, p) for g, l in games.items() for p in l]
    R["plate_appearances"] = len(pas)
    R["events_null"] = sum(p["events"] is None for _, p in pas)

    # 1) 앞뒤가 맞는가
    c = Counter()
    ex = defaultdict(list)

    def bad(k, g, p):
        c[k] += 1
        if len(ex[k]) < 3:
            ex[k].append(f"{g} 타석{p['n']} {p['inning']}{p['half']}")

    formula = Counter()
    halves = 0
    for g, l in games.items():
        prev = None
        for p in l:
            new = prev is None or (p["inning"], p["half"]) != (prev["inning"], prev["half"])
            if not p["const"]:
                bad("타석 안에서 값이 다름", g, p)
            if new:
                halves += 1
                k, base_score = 0, p["score"]
                if p["outs"] != 0: bad("이닝 시작 아웃≠0", g, p)
                if any(occ(p["bases"])): bad("이닝 시작 주자 있음", g, p)
                if prev is not None and prev["post_outs"] != 3: bad("3아웃 전에 이닝 바뀜", g, p)
            else:
                c["이웃 타석"] += 1
                if p["outs"] != prev["post_outs"]: bad("아웃이 안 이어짐", g, p)
                if occ(p["bases"]) != occ(prev["post_bases"]): bad("주자 유무가 안 이어짐", g, p)
                if p["score"] != prev["post_score"]: bad("점수가 안 이어짐", g, p)
            if p["post_score"] - p["score"] != p["runs"]: bad("점수 변화≠runs_scored", g, p)
            # 2) 공식: 이 타석이 시작될 때 끝난 타석 수
            v = p["outs"] + sum(occ(p["bases"])) + p["score"] - base_score
            formula["ok" if v == k else "bad"] += 1
            if v != k: bad(f"공식 어긋남 ({v - k:+d})", g, p)
            k += p["events"] is not None
            prev = p
    R["half_innings"] = halves
    R["consistency_problems"] = {k: v for k, v in c.items()}
    R["examples"] = ex
    R["formula"] = pct(formula["ok"], sum(formula.values()))

    # 카운트: 투구 결과로 다음 카운트가 맞는가, 마지막 공이 삼진/볼넷과 맞는가
    cnt = Counter()
    for _, p in pas:
        for a, b in zip(p["pitches"], p["pitches"][1:]):
            if a["pitch_result"] is None: cnt["결과 없음"] += 1; continue
            B, S = a["balls"], a["strikes"]
            if a["pitch_result"] == "B": B += 1
            elif a["pitch_result"] in "TSVW": S += 1
            elif a["pitch_result"] == "F": S = min(2, S + 1)
            cnt["ok" if (B, S) == (b["balls"], b["strikes"]) else "bad"] += 1
        z = p["last"]
        if p["events"] == "strikeout": cnt["삼진: 2S에서 끝남" if z["strikes"] == 2 else "삼진: 2S 아님"] += 1
        if p["events"] == "walk": cnt["볼넷: 3B에서 볼" if z["balls"] == 3 and z["pitch_result"] == "B" else "볼넷: 고의4구 등"] += 1
    R["count_check"] = dict(cnt)

    # 3) 10종 라벨
    L = Counter()
    for g, l in games.items():
        for i, p in enumerate(l):
            e = p["events"]
            if e in ("strikeout", "walk", "hit_by_pitch", "double_play", "sac_bunt", "sac_fly"): L[e] += 1
            if p["post_outs"] == 3: L["inning_end"] += 1
            if e == "strikeout" and (p["batter"] in p["post_bases"] or p["post_outs"] == p["outs"]): L["dropped_third_strike(출루)"] += 1
            for q in p["pitches"]:
                if q["pitch_result"] == "F": L["foul_two_strike" if q["strikes"] == 2 else "foul"] += 1
                if q["pitch_result"] == "W" and q["strikes"] == 2 and e != "strikeout": L["2S 번트파울인데 삼진 아님"] += 1
            if e == "double_play" and p["post_outs"] - p["outs"] != 2: L["병살인데 아웃+2 아님"] += 1
            if e == "sac_fly" and p["runs"] < 1: L["희생플라이인데 득점 0"] += 1
            if e == "sac_bunt" and p["post_outs"] - p["outs"] > 1: L["희생번트인데 아웃+2"] += 1
    R["labels"] = dict(L)

    # 4) 스코어보드 변화(마지막 공의 카운트, 아웃, 주자 유무, 득점)만 보면 무엇인가
    amb = defaultdict(Counter)
    for _, p in pas:
        e = p["events"] or "타석 미완료"
        z, b0, b1 = p["last"], occ(p["bases"]), occ(p["post_bases"])
        do, runs = p["post_outs"] - p["outs"], p["runs"]
        third = p["post_outs"] == 3
        # 강제 진루 모양: 타자가 1루, 앞이 막힌 주자만 한 칸씩
        f = list(b0)
        fr = 0
        if not f[0]: f[0] = True
        elif not f[1]: f[1] = True
        elif not f[2]: f[2] = True
        else: fr = 1
        forced = do == 0 and b1 == tuple(f) and runs == fr
        if forced and z["balls"] == 3: amb["3볼 + 타자 1루·밀린 주자만 진루"][e] += 1
        if forced and z["balls"] < 3: amb["3볼 아님 + 타자 1루·밀린 주자만 진루"][e] += 1
        if do == 1 and not third and b0 == b1 and runs == 0:
            amb["2S + 아웃+1 + 주자 그대로" if z["strikes"] == 2 else "2S 아님 + 아웃+1 + 주자 그대로"][e] += 1
        if third and do == 1 and z["strikes"] == 2: amb["2S + 세 번째 아웃"][e] += 1
        if do == 1 and not third and runs == 1 and b0[2] and not b1[2]: amb["아웃+1 + 3루 주자 득점"][e] += 1
        if do == 1 and not third and runs == 0 and b0 == (True, False, False) and b1 == (False, True, False): amb["아웃+1 + 1루→2루"][e] += 1
        if do == 1 and not third and runs == 0 and b0 == (True, True, False) and b1 == (False, True, True): amb["아웃+1 + 1·2루→2·3루"][e] += 1
        if do == 1 and not third and runs == 0 and b0 == (False, True, False) and b1 == (False, False, True): amb["아웃+1 + 2루→3루"][e] += 1
        if do == 1 and not third and runs == 0 and b0 == b1 == (True, False, False) and z["strikes"] < 2: amb["2S 아님 + 1루 그대로 + 아웃+1"][e] += 1
        if do == 2: amb["아웃+2"][e] += 1
    R["scoreboard_only"] = {k: {"total": sum(v.values()), **{e: f"{n} ({100 * n / sum(v.values()):.1f}%)" for e, n in v.most_common(6)}} for k, v in amb.items()}
    return R


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    res = main(sys.argv[1])
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
