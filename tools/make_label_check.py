"""
정답 점검표(label_check.html)의 자료 만들기 → eval_results/label_check_items.json

  - 정답 72개: eval_results/*_ground_truth.json 에서 그대로 읽음 (다시 적지 않음)
  - 함정 장면: AI가 "규칙 자막이 필요 없는 장면"으로 본 순간. 섞어 두어야 빠진 정답도 찾을 수 있음
  - 시험 당시 자막(predictions): 사람이 정답을 고쳤을 때 F1을 다시 계산하는 데 씀.
    기록된 TP/FP/FN과 개수가 다르면 만들지 않고 멈춤

실행:  python tools/make_label_check.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "eval_results"
TOL = 5

# (키, 이름, 정답 파일, 영상)
TESTS = [
    ("test1", "1차 (KS 4차전 5~10분)", "heldout_ground_truth.json", "videos/ks4_5to10min.mp4"),
    ("test2", "2차 (KS 4차전 10~15분)", "test2_ground_truth.json", "videos/ks4_10to15min.mp4"),
    ("test3", "3차 (KS 4차전 15~20분)", "test3_ground_truth.json", "videos/ks4_15to20min.mp4"),
    ("test4", "4차 (KS 5차전 0~5분)", "test4_ground_truth.json", "videos/ks5_first5min.mp4"),
    ("test5", "5차 (KS 3차전 0~5분)", "test5_ground_truth.json", "videos/ks3_first5min.mp4"),
    ("test6", "6차 (KS 2차전 5~10분)", "test6_ground_truth.json", "videos/ks2_5to10min.mp4"),
    ("test7", "7차 (KS 1차전 5~10분)", "test7_ground_truth.json", "videos/ks1_5to10min.mp4"),
    ("test8", "8차 (PO 1차전 5~10분)", "test8_ground_truth.json", "videos/po1_5to10min.mp4"),
]

# 함정 장면: 시험 때 어느 버전이든 잘못된 자막을 낸 순간 + 스코어보드 모양이 헷갈리는 순간.
# 설명은 각 정답 파일의 not_rule_events(시스템 실행 전 작성)에서 옮김.
# 별도 설명이 없는 순간은 "AI가 정답에 넣지 않음"으로 적음
NONE = "AI가 정답에 넣지 않은 장면 (따로 적어 둔 설명 없음)"
DECOYS = {
    "test1": [(74, "주자일소 2루타"), (144, "땅볼 아웃")],
    "test2": [(140, "1루 땅볼 아웃 사이 득점"), (270, "2타점 적시타")],
    "test3": [(63, "중견수 뜬공"), (264, "2루 땅볼")],
    "test4": [(178, "3-2에서 1루 땅볼 아웃"), (197, NONE), (225, "3-2에서 안타"), (275, NONE), (290, NONE), (299, "앞선 희생플라이의 점수가 늦게 반영됨")],
    "test5": [(250, NONE), (258, "뜬공 아웃"), (288, "3-1에서 안타")],
    "test6": [(106, "2사 2-0에서 실책 출루"), (138, "우전 안타"), (228, "2루타")],
    "test7": [(146, "3-1에서 2루타"), (161, "투런 홈런")],
    "test8": [(66, "1-2에서 안타"), (205, "0-2에서 유격수 땅볼 아웃"), (264, "3-2에서 파울 플라이 아웃"), (295, "2-2에서 안타")],
}

# 시험 당시 버전의 자막. src: run = 그 버전 감지 코드를 다시 돌린 결과가 기록과 같음,
# rec = 시험 때의 기록(per_event/errors)에서 되살림 → 맞은 자막의 시각은 정답 시각으로 둠(실제와 최대 5초 차이)
P = lambda s: [[float(a), b] for a, b in (x.split(":") for x in s.split())]
PRED = {
    "test1": {"version": "v1", "F": ("rec", (8, 0, 4), P("18:walk 104:inning_end 135:inning_end 165:inning_end 172:walk 251:walk 288:inning_end 296:walk"))},
    "test2": {"version": "v2", "F": ("rec", (8, 2, 7), P("21:infield_fly 83:inning_end 107:wild_pitch 140:sac_fly 145:walk 233:inning_end 238:walk 252:sac_bunt 259:walk 295.8:inning_end"))},
    "test3": {"version": "v3", "F": ("rec", (8, 2, 3), P("34:inning_end 42:walk 72:walk 79:walk 119:inning_end 165:inning_end 229:inning_end 258:inning_end 264:strikeout 281:strikeout"))},
    "test4": {
        "version": "v4",
        "A": ("run", (3, 2, 4), P("159.2:inning_end 177.7:strikeout 217.7:inning_end 224.7:walk 281.8:sac_fly")),
        "F": ("run", (4, 5, 3), P("146.2:strikeout 159.2:strikeout 177.7:strikeout 205.2:strikeout 217.7:foul 224.7:walk 262.7:sac_bunt 274.8:sac_bunt 281.8:sac_fly")),
    },
    "test5": {
        "version": "v5",
        "A": ("run", (2, 1, 1), P("238.7:inning_end 269.8:walk 287.8:walk")),
        "F": ("run", (2, 1, 1), P("238.7:inning_end 269.8:walk 287.8:walk")),
    },
    # 6차: 지금은 판독 수정('4' OCR) 때문에 다시 돌리면 달라짐 → 기록대로 3개만
    "test6": {
        "version": "v6",
        "A": ("rec", (3, 0, 4), P("92.6:inning_end 130.1:inning_end 172.7:inning_end")),
        "F": ("rec", (3, 0, 4), P("92.6:inning_end 130.1:inning_end 172.7:inning_end")),
    },
    "test7": {
        "version": "v7",
        "A": ("run", (6, 0, 4), P("66.6:inning_end 137.1:inning_end 214.7:inning_end 221.7:walk 255.8:walk 268.3:walk")),
        "F": ("run", (8, 2, 2), P("39.5:tag_up 66.6:sac_bunt 66.6:inning_end 92.6:inning_end 137.1:sac_bunt 137.1:inning_end 214.7:inning_end 221.7:walk 255.8:walk 268.3:walk")),
    },
    # 8차 F: 지금 다시 돌리면 받아쓰기 교정 때문에 264초 삼진이 빠짐 → 기록대로 되돌려 넣음
    "test8": {
        "version": "v8",
        "A": ("run", (4, 3, 3), P("11:inning_end 52.5:inning_end 137.1:inning_end 190.7:inning_end 205.2:strikeout 233.2:inning_end 263.8:strikeout")),
        "F": ("rec", (4, 3, 3), P("11:inning_end 41:abs 52.5:inning_end 137.1:inning_end 190.7:inning_end 233.2:inning_end 263.8:strikeout")),
    },
}


def score(truth, events):
    """js/eval.js Eval.score 와 같은 방식 (정답 순서대로, ±TOL초 안의 첫 자막)"""
    used = set()
    for t, ty in truth:
        k = next((k for k, (et, ety) in enumerate(events) if k not in used and ety == ty and abs(et - t) <= TOL), None)
        if k is not None:
            used.add(k)
    tp = len(used)
    return tp, len(events) - tp, len(truth) - tp


def main():
    tests, items, total = [], [], 0
    for key, name, gt_file, video in TESTS:
        gt = json.loads((RES / gt_file).read_text(encoding="utf-8"))
        events = gt.get("events") or gt["events_covered"]
        total += len(events)
        truth = [(e["t"], e["type"]) for e in events]
        for mode in ("A", "F"):
            if mode in PRED[key]:
                src, want, ev = PRED[key][mode]
                got = score(truth, ev)
                assert got == want, f"{key} {mode}: 기록 {want} ≠ 계산 {got}"
        byt = {}
        for e in events:  # 같은 시각의 정답은 한 장면으로 (8차 45초: 삼진 + 공수교대)
            byt.setdefault(e["t"], []).append(e)
        mine = [{"t": t, "labels": [e["type"] for e in es], "why": " / ".join(e["evidence"] for e in es)} for t, es in byt.items()]
        for t, why in DECOYS[key]:
            assert all(abs(t - m["t"]) > 4 for m in mine), f"{key} {t}: 정답 장면과 겹침"
            mine.append({"t": t, "labels": [], "why": why})
        for m in sorted(mine, key=lambda m: m["t"]):
            items.append({"id": f"{key}-{m['t']}", "test": key, **m})
        tests.append({
            "key": key, "name": name, "video": video, "version": PRED[key]["version"],
            "pred": {m: {"src": PRED[key][m][0], "events": PRED[key][m][2]} for m in ("A", "F") if m in PRED[key]},
        })
    assert total == 72, total
    out = {"tol": TOL, "tests": tests, "items": items}
    (RES / "label_check_items.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"장면 {len(items)}개 (정답 {total}개 + 함정 {sum(not i['labels'] for i in items)}개), 기록과 F1 일치 확인")


if __name__ == "__main__":
    main()
