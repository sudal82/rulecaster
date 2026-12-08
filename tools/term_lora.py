r"""
용어 캐치 2차 (LLM 보완): Qwen2.5-1.5B + LoRA가 해설 한 문장에서 "말한 용어"(사전 id)를 고른다.
  - 1차 단어 찾기(js/terms_catch.js와 같은 규칙)가 못 하는 두 가지를 맡는다
      ① 문맥 확인: ◆ 용어(마무리·아웃·볼 등)가 야구 용어로 쓰였나
      ② 놓친 표현: 돌려 말한 것("두 개 잡아냅니다"→병살), 받아쓰기 오류("평설탕"→병살)
  - 학습: 직접 쓴 문장 + 실제 해설(정규시즌 하이라이트 12경기 + 개발 12구간, 단어 찾기 자동 정답,
          ◆ 용어는 7B가 문맥을 판정). 평가 경기(새 경기 10~14차)는 학습에 쓰지 않는다.

  python -X utf8 tools\term_lora.py data      # 학습 데이터 만들기 (◆ 판정에 로컬 Ollama 7B 사용)
  python -X utf8 tools\term_lora.py train     # LoRA 학습 → data_ext/lora_terms
  python -X utf8 tools\term_lora.py run       # 새 경기 10~14차에 돌려 1차와 비교 → eval_cache/terms/
"""
import glob
import json
import random
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import train_commentary as tc  # noqa: E402  (받아쓰기 오류 흉내 corrupt)

OUT = ROOT / "eval_cache/terms"
OUT.mkdir(parents=True, exist_ok=True)
QWEN = ROOT / "data_ext/qwen2.5-1.5b-instruct"
LORA = ROOT / "data_ext/lora_terms"
D = json.loads((ROOT / "data/terms.json").read_text(encoding="utf-8"))
TERMS, NOT_TERM = D["terms"], D["not_term"]
BY = {t["id"]: t for t in TERMS}
IDS = [t["id"] for t in TERMS]
CTX = {t["id"] for t in TERMS if t["context_check"]}
TRAIN_FILES = sorted(glob.glob(str(ROOT / "eval_cache/rs/rs*/turbo.json"))) + sorted(glob.glob(str(ROOT / "eval_cache/live_stt/turbo/*.json")))
TEST = ["test10", "test11", "test12", "test13", "test14"]

SYS = "야구 중계 해설 한 문장에서 해설자가 말한 야구 용어를 사전 id로 모두 적는다. 받아쓰기 오류는 원래 말로 생각한다. 일상적인 뜻으로 쓴 말은 적지 않는다. 없으면 none."

# ◆ 용어라도 이 별칭으로 나오면 뜻이 하나뿐이라 문맥 확인 없이 용어로 봄
SURE = {"몸에 맞는 공", "몸에 맞는 볼", "히트 바이 피치", "스트라이크 존", "스트라이크존", "비디오 판독", "비디오판독", "투수 교체", "클로저",
        "볼카운트", "볼 데드", "볼데드", "볼 판정"}

# ---------------- 1차 단어 찾기 (js/terms_catch.js와 같은 규칙) ----------------
# 뜻이 하나뿐인 용어를 ◆ 용어보다 먼저, 그 안에서는 긴 별칭부터 ("땅볼입니다"는 땅볼, "대타 임병욱"은 대타)
ALIASES = sorted(((a.replace(" ", ""), t["id"], a) for t in TERMS for a in t["aliases"]), key=lambda x: (x[1] in CTX, -len(x[0])))


def find(text):
    s = text.replace(" ", "")
    for w in NOT_TERM:
        w = w.replace(" ", "")
        s = s.replace(w, "□" * len(w))
    hits = []
    for a, tid, word in ALIASES:
        i = s.find(a)
        while i >= 0:
            s = s[:i] + "■" * len(a) + s[i + len(a):]
            if tid not in [h[0] for h in hits]:
                hits.append((tid, word, i))
            i = s.find(a)
    return [(t, w) for t, w, _ in sorted(hits, key=lambda h: h[2])]


# ---------------- 직접 쓴 문장 ----------------
# 돌려 말한 표현 (용어 이름은 안 나오지만 그 용어를 말한 것)
PARA = {
    "double_play": ["두 개 잡아냅니다", "한 번에 아웃카운트 두 개", "4-6-3으로 이어집니다", "6-4-3 연결됩니다", "2루 거쳐 1루까지 다 잡았어요", "주자와 타자 모두 아웃"],
    "strikeout": ["방망이가 헛돕니다, 돌려세웁니다", "서서 당했습니다", "꼼짝 못 하고 세 번째 스트라이크", "헛방망이로 물러납니다", "K를 하나 추가합니다"],
    "walk": ["볼 네 개로 1루에 나갑니다", "스트레이트로 내보냅니다", "4개의 볼로 출루"],
    "hbp": ["몸에 맞습니다", "팔꿈치를 맞혔어요", "등 쪽으로 공이 들어갔어요, 1루로 나갑니다", "헬멧 쪽으로 날아왔습니다"],
    "home_run": ["담장을 넘어갑니다", "넘어갔습니다!", "아치를 그립니다", "펜스 밖으로 사라집니다", "관중석에 꽂힙니다"],
    "steal": ["2루를 훔칩니다", "뛰었습니다, 여유 있게 살았어요", "3루까지 훔쳐 냅니다"],
    "caught_stealing": ["뛰었는데 2루에서 잡혔습니다", "포수의 송구가 정확했어요, 주자 아웃"],
    "sac_fly": ["외야 뜬공에 3루 주자 들어옵니다", "희생 타구로 한 점"],
    "sac_bunt": ["주자를 2루로 보내는 번트", "자신은 죽고 주자를 진루시킵니다"],
    "side_out": ["세 번째 아웃카운트를 잡아냅니다", "이렇게 공격이 끝납니다", "체인지입니다"],
    "error": ["공을 놓칩니다, 기록은 수비 실수", "글러브에서 공이 빠집니다", "악송구가 나옵니다"],
    "wild_pitch": ["공이 포수 뒤로 빠집니다", "원바운드 공을 포수가 막지 못합니다"],
    "pickoff": ["1루에 던져 봅니다", "1루 주자를 묶어 둡니다"],
    "rbi": ["타자가 한 점을 불러들입니다", "주자를 불러들이는 타구"],
    "walkoff": ["경기를 끝내는 한 방", "이 안타로 경기 끝납니다"],
    "full_count": ["3-2까지 갑니다", "꽉 찬 카운트"],
    "bases_loaded": ["베이스가 꽉 찼습니다", "1, 2, 3루가 다 찼어요"],
    "pitcher_roles": ["불펜이 움직입니다", "투수를 바꿉니다", "뒷문을 지키는 투수가 나옵니다"],
    "tag_up": ["공이 잡히는 걸 보고 출발합니다", "베이스를 밟고 다시 뜁니다"],
    "infield_fly": ["내야 뜬공, 심판이 자동 아웃을 선언합니다"],
    "video_review": ["다시 보기 요청합니다", "판정을 다시 확인합니다"],
}
# ◆ 용어를 일상 뜻으로 쓴 문장 (적으면 안 됨)
EVERYDAY = [
    "오늘 경기 준비는 잘 마무리됐다고 하네요", "공격이 이렇게 마무리됩니다", "시즌을 잘 마무리하고 싶겠죠", "인터뷰를 마무리하고 들어갑니다",
    "선발 라인업을 소개해 드리겠습니다", "올 시즌 구원 이야기를 좀 해 볼까요", "팀의 세대교체 시기",
    "아웃카운트는 상관없이 과감하게", "타이밍이 조금 늦었어요", "볼이 손에서 잘 빠져나갑니다", "볼 끝이 좋네요",
    "타임라인을 보면 지난주부터", "잠깐 숨 고르는 시간입니다", "이 존 근처로 계속 던지네요",
    "득점권에서 약했던 선수죠", "세이프티 스퀴즈 사인이 나올까요", "판도가 바뀌었습니다", "어필 포인트가 있는 선수예요",
    "득점 지원을 많이 못 받았어요", "타선이 득점을 내지 못하고 있습니다",
]
# ◆ 용어를 야구 용어로 쓴 문장
CTX_POS = [
    ("마무리 투수가 올라옵니다", ["pitcher_roles"]), ("선발 투수가 6이닝을 버텨 줬어요", ["pitcher_roles", "inning"]),
    ("불펜에서 몸을 풀고 있습니다", ["pitcher_roles"]), ("1루에서 아웃!", ["out"]), ("세이프! 손이 먼저 들어갔어요", ["safe"]),
    ("볼 판정이 나옵니다", ["ball"]), ("스트라이크 존 낮은 쪽을 찌릅니다", ["strike_zone"]), ("타임을 요청합니다", ["time"]),
    ("비디오 판독을 신청합니다", ["video_review"]), ("판독 결과 아웃으로 번복", ["video_review", "out"]), ("홈을 밟아 득점", ["run"]),
    ("2루 주자가 득점합니다", ["run"]), ("수비 측이 3루 어필을 합니다", ["appeal"]), ("공을 완벽하게 포구했어요", ["catch"]),
    ("몸에 맞는 볼로 1루로", ["hbp"]), ("데드볼! 팔에 맞았어요", ["hbp"]), ("볼카운트 1볼 2스트라이크", ["count"]),
]
# 영어·외래어로 부른 이름
PARA_EN = {
    "hbp": ["히트 바이 피치로 1루에 나갑니다", "hit by pitch"], "double_play": ["double play", "더블 플레이 완성"],
    "full_count": ["full count", "풀 카운트 승부"], "home_run": ["home run", "홈런 볼"], "strikeout": ["strike out", "삼진 처리"],
    "walkoff": ["walk-off", "워크오프 히트"], "steal": ["stolen base", "스틸 성공"], "error": ["에러가 나옵니다", "error"],
    "wild_pitch": ["wild pitch"], "passed_ball": ["passed ball"], "sac_fly": ["sacrifice fly"], "sac_bunt": ["sacrifice bunt"],
}
# ◆ 용어를 야구 용어로 쓴 문장 (더 다양하게: 붙여 쓴 말, 짧은 말)
CTX_POS2 = [
    ("ABS존 바깥쪽으로 빠집니다", ["abs", "strike_zone"]), ("하이존에 걸칩니다", ["strike_zone"]), ("로우존 공을 잘 참았어요", ["strike_zone"]),
    ("존 안으로 들어옵니다", ["strike_zone"]), ("존 끝에 걸쳤어요", ["strike_zone"]), ("존을 넓게 쓰네요", ["strike_zone"]),
    ("포구를 못 했습니다", ["catch"]), ("포구가 안 됐어요", ["catch"]), ("포구 과정에서 공이 빠집니다", ["catch"]), ("캐치! 잡아냅니다", ["catch"]),
    ("아웃입니다", ["out"]), ("2루에서 아웃", ["out"]), ("타자 주자 아웃", ["batter_runner", "out"]),
    ("세이프입니다", ["safe"]), ("간발의 차로 세이프", ["safe"]), ("볼, 바깥쪽 빠집니다", ["ball"]), ("볼 하나 더 골라냅니다", ["ball"]),
    ("스트라이크! 루킹", ["strike"]), ("초구 스트라이크", ["strike"]), ("카운트 싸움", ["count"]), ("유리한 카운트를 잡았어요", ["count"]),
    ("투수 교체입니다", ["pitcher_roles"]), ("선발 투수 강판", ["pitcher_roles"]), ("구원 등판합니다", ["pitcher_roles"]), ("클로저가 나옵니다", ["pitcher_roles"]),
    ("득점 인정", ["run"]), ("홈인! 한 점", ["run"]), ("판독 결과가 나옵니다", ["video_review"]), ("심판에게 어필합니다", ["appeal"]),
    ("타임 걸고 마운드 방문", ["time"]), ("볼 데드 선언", ["dead_ball"]), ("사구로 출루합니다", ["hbp"]),
]
# 용어처럼 보이지만 용어가 아닌 말 (적으면 안 됨)
HARD_NEG = [
    "타이밍을 뺏겼어요", "타이밍이 잘 맞았습니다", "스윙 타이밍", "타임라인을 보면", "좌투수를 상대로 강하죠", "우투수 공을 잘 칩니다", "좌완 투수입니다",
    "투수가 공을 던집니다", "투수 쪽 땅볼 아닙니다, 공을 기다리고 있죠", "오늘 마운드에 선 투수", "볼 끝이 살아 있어요", "볼 스피드가 좋습니다",
    "볼배합이 좋네요", "아웃코스로 던집니다", "몸쪽 승부", "세이프티 번트 자세", "아웃사이드 공략", "존재감이 큰 선수", "카운터 펀치를 날립니다",
    "마무리 훈련 때 준비했죠", "경기를 마무리 지었습니다", "공격이 마무리됐습니다", "선발 출전 명단", "선발 라인업에 들었어요", "구원 받았다고 할까요",
    "판단이 빨랐어요", "어필이 되는 선수", "타격감이 좋아요", "득점권 기회", "기록이 좋습니다", "타임스 기자가", "한 템포 늦었어요",
    "응원석이 뜨겁습니다", "관중이 가득 찼습니다", "오늘 날씨가 덥네요", "지난 시즌 성적", "장갑을 고쳐 낍니다", "벤치 분위기가 좋아요",
]
POS_TPL = ["{w}!", "{w}입니다", "여기서 {w}", "{who} {w}", "방금 그 장면이 {w}", "{w} 상황입니다", "{w} 나옵니다", "{w}, 이게 크네요", "아, {w}"]
WHO = ["김 선수", "박 선수", "이 선수", "외국인 타자", "선두 타자", "후속 타자", "2번 타자", "포수"]


def lab(ids):
    return ", ".join(ids) if ids else "none"


def stt_noise(text, word, rng, p=0.35):
    """용어 부분만 받아쓰기 오류처럼 흔듦 (평설탕 같은 경우)"""
    i = text.find(word)
    if i < 0:
        return tc.corrupt(text, rng, 0.05)
    return text[:i] + tc.corrupt(word, rng, p) + text[i + len(word):]


# 소리가 비슷한 자모끼리만 바꿈 (희생번트→기생번트, 병살타→평설탕 같은 실제 받아쓰기 오류 모양)
_CHO = [[0, 1, 15, 18], [3, 4, 16], [7, 8, 17], [12, 13, 14], [9, 10], [2, 5], [6, 7], [11, 18]]
_JUNG = [[1, 5, 3, 7, 10, 11, 15], [0, 4], [4, 8], [6, 12], [8, 13], [13, 18], [18, 19, 20], [2, 6], [0, 9], [4, 14], [16, 20], [13, 17]]
_JONG = [[0, 21, 4, 16, 8], [1, 7, 17, 19, 0], [4, 21], [8, 0]]


def _near(x, groups, rng):
    gs = [g for g in groups if x in g]
    if not gs:
        return x
    return rng.choice([y for y in rng.choice(gs) if y != x] or [x])


def sound_noise(word, rng, n=None):
    """단어 안 한두 글자를 소리 비슷한 글자로 바꿈. 띄어쓰기도 가끔 바꿈"""
    cs = list(word)
    idx = [i for i, ch in enumerate(cs) if 0 <= ord(ch) - 0xAC00 < 11172]
    if not idx:
        return word
    for i in rng.sample(idx, min(len(idx), n or (1 if len(idx) <= 2 or rng.random() < 0.55 else 2))):
        c = ord(cs[i]) - 0xAC00
        a, b, k = c // 588, c % 588 // 28, c % 28
        for _ in range(rng.choice([1, 1, 1, 1, 2])):
            r = rng.random()
            if r < 0.4:
                a = _near(a, _CHO, rng)
            elif r < 0.75:
                b = _near(b, _JUNG, rng)
            else:
                k = _near(k, _JONG, rng)
        cs[i] = chr(0xAC00 + a * 588 + b * 28 + k)
    w = "".join(cs)
    if " " in w and rng.random() < 0.3:
        w = w.replace(" ", "")
    return w


def noisy_term(t, rng, tries=20):
    """용어 별칭을 소리 비슷하게 흔든 말. 원래 별칭이 그대로 남거나 다른 용어가 되면 버림"""
    for _ in range(tries):
        w = rng.choice(t["aliases"])
        if len(w.replace(" ", "")) < 2:
            continue
        v = sound_noise(w, rng)
        if v.replace(" ", "") == w.replace(" ", "") or find(v):
            continue
        return v
    return None


def synth(rng, plain):
    out = []
    ctx_side = lambda s: (rng.choice(plain) + " " + s) if rng.random() < 0.35 else (s + " " + rng.choice(plain)) if rng.random() < 0.3 else s
    for t in TERMS:  # 모든 용어: 별칭으로 만든 기본 문장
        for _ in range(8 if t["id"] not in CTX else 4):
            w = rng.choice(t["aliases"])
            s = rng.choice(POS_TPL).format(w=w, who=rng.choice(WHO))
            if rng.random() < 0.3:
                s = stt_noise(s, w, rng)
            out.append((ctx_side(s), [t["id"]]))
    for tid, ps in PARA.items():  # 돌려 말한 것
        for p in ps:
            for _ in range(5):
                s = p if rng.random() < 0.7 else tc.corrupt(p, rng, 0.06)
                out.append((ctx_side(s), [tid]))
    for s in EVERYDAY:  # 일상 뜻
        for _ in range(6):
            out.append((ctx_side(tc.corrupt(s, rng, 0.03)), []))
    for s, ids in CTX_POS + CTX_POS2:  # ◆ 용어를 용어로
        for _ in range(5):
            out.append((ctx_side(tc.corrupt(s, rng, 0.03)), ids))
    for tid, ps in PARA_EN.items():  # 영어·외래어 이름
        for p in ps:
            for _ in range(4):
                out.append((ctx_side(p), [tid]))
    for s in HARD_NEG:  # 용어처럼 보이는 일상어
        for _ in range(6):
            out.append((ctx_side(tc.corrupt(s, rng, 0.03)), []))
    for t in TERMS:  # 소리 비슷한 받아쓰기 오류 → 원래 용어
        if len(min(t["aliases"], key=len).replace(" ", "")) < 2 and t["id"] in CTX:
            continue  # '볼'·'존' 한 글자는 흔들면 아무 말이나 됨
        for _ in range(12 if t["id"] not in CTX else 5):
            v = noisy_term(t, rng)
            if v:
                out.append((ctx_side(rng.choice(POS_TPL).format(w=v, who=rng.choice(WHO))), [t["id"]]))
    for _ in range(1500):  # 아무 용어도 없는 문장을 흔들어도 none (모르는 말에 용어를 지어내지 않게)
        s = rng.choice(plain)
        out.append((" ".join(sound_noise(x, rng, 1) if rng.random() < 0.3 else x for x in s.split()), []))
    return out


# ---------------- 실제 해설: 자동 정답 (◆는 7B가 판정) ----------------
def ollama_judge(sent, tid, word):
    t = BY[tid]
    prompt = (f"야구 중계 해설 문장: \"{sent}\"\n이 문장에서 '{word}'가 야구 용어 '{t['term']}'(뜻: {t['easy']}) 의미로 쓰였나? "
              "다른 뜻(일상어, 다른 말의 일부)이면 false.")
    body = {"model": "qwen2.5vl:7b", "stream": False, "options": {"temperature": 0},
            "format": {"type": "object", "properties": {"used": {"type": "boolean"}}, "required": ["used"]},
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return bool(json.loads(json.loads(r.read())["message"]["content"])["used"])


def real_sentences(files):
    out = []
    for f in files:
        for seg in json.loads(Path(f).read_text(encoding="utf-8")):
            s = seg["text"].strip()
            if len(s) >= 4:
                out.append(s)
    return out


def make_data():
    import gentle
    rng = random.Random(0)
    sents = real_sentences(TRAIN_FILES)
    cache_p = OUT / "judge_cache.json"
    cache = json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else {}
    real, n_judge = [], 0
    for s in sents:
        ids = []
        for tid, word in find(s):
            if tid in CTX and word not in SURE:
                k = f"{tid}|{s}"
                if k not in cache:
                    t0 = time.time()
                    cache[k] = ollama_judge(s, tid, word)
                    n_judge += 1
                    gentle.rest(time.time() - t0)
                    if n_judge % 20 == 0:
                        cache_p.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
                        print("judge", n_judge, flush=True)
                if word == "투수 교체":
                    pass
                elif not cache[k] or (tid == "pitcher_roles" and re.search(word + r"\s*(짓|지었|지어|되|됐|돼|했|하)", s)):
                    continue  # 7B가 놓치는 '마무리 지었다/됐다' 같은 일상 뜻은 규칙으로 거름
            ids.append(tid)
        real.append((s, ids))
    cache_p.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
    plain = [s for s, ids in real if not ids]
    pos = [x for x in real if x[1]]
    neg = rng.sample(plain, min(len(plain), 1500))
    data = synth(rng, plain) + pos * 2 + [(s, []) for s in neg]
    rng.shuffle(data)
    (OUT / "train.json").write_text(json.dumps([{"x": s, "y": ids} for s, ids in data], ensure_ascii=False, indent=0), encoding="utf-8")
    rej = sum(1 for v in cache.values() if not v)
    print(f"실제 문장 {len(real)} (용어 있음 {len(pos)}), 7B 판정 {len(cache)}건 중 일상어 {rej}, 학습 예시 {len(data)}")


# ---------------- 학습 ----------------
def train():
    import os
    import gentle  # noqa: F401  (우선순위 최저 · CPU 2개)
    import torch
    torch.cuda.set_per_process_memory_fraction(float(os.getenv("TRAIN_MEM", "0.8")))  # 그래픽 메모리를 다 채우지 않게 (화면·브라우저 몫 남김)
    MB = int(os.getenv("TRAIN_MB", "4"))  # 한 번에 GPU에 올리는 문장 수 (작을수록 메모리 덜 씀)
    PAUSE = float(os.getenv("TRAIN_PAUSE", "0.3"))  # 한 스텝마다 쉬는 초 (GPU를 잠깐씩 비워 줌)
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer
    data = json.loads((OUT / "train.json").read_text(encoding="utf-8"))
    tok = AutoTokenizer.from_pretrained(QWEN)
    model = AutoModelForCausalLM.from_pretrained(QWEN, dtype=torch.bfloat16, device_map="cuda")
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
                                             target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    ex = []
    for d in data:
        p = tok.apply_chat_template([{"role": "system", "content": SYS}, {"role": "user", "content": d["x"]}], tokenize=False, add_generation_prompt=True)
        a, b = tok(p, add_special_tokens=False)["input_ids"], tok(lab(d["y"]) + "<|im_end|>", add_special_tokens=False)["input_ids"]
        ex.append((a + b, [-100] * len(a) + b))
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=2e-4)
    BS, EPOCHS = 16, 2
    steps = EPOCHS * ((len(ex) + BS - 1) // BS)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 20) * max(0.0, 1 - s / steps))
    model.train()
    t0, step, losses = time.time(), 0, []
    for ep in range(EPOCHS):
        random.Random(ep).shuffle(ex)
        for i in range(0, len(ex), BS):
            b = ex[i:i + BS]
            L = max(len(x) for x, _ in b)
            ids = torch.tensor([x + [tok.pad_token_id] * (L - len(x)) for x, _ in b], device="cuda")
            lb = torch.tensor([y + [-100] * (L - len(y)) for _, y in b], device="cuda")
            att = torch.tensor([[1] * len(x) + [0] * (L - len(x)) for x, _ in b], device="cuda")
            loss = 0.0
            for j in range(0, len(b), MB):
                l = model(input_ids=ids[j:j + MB], attention_mask=att[j:j + MB], labels=lb[j:j + MB]).loss * len(b[j:j + MB]) / len(b)
                l.backward()
                loss += l.item()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step(); sched.step(); opt.zero_grad()
            losses.append(loss); step += 1
            time.sleep(PAUSE)
            if step % 20 == 0:
                print(f"step {step}/{steps} loss {sum(losses[-20:]) / 20:.4f} {time.time() - t0:.0f}s", flush=True)
    model.save_pretrained(LORA)
    (OUT / "train_log.json").write_text(json.dumps({"examples": len(ex), "epochs": EPOCHS, "steps": step, "first_loss": sum(losses[:20]) / 20,
        "last_loss": sum(losses[-20:]) / 20, "minutes": (time.time() - t0) / 60}, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------- 새 경기에 돌려 1차와 비교 ----------------
def parse(txt):
    return [x for x in re.split(r"[,\s]+", txt.strip()) if x in BY]


def _jamo(s):
    o = []
    for ch in s:
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172:
            o += [chr(0x1100 + c // 588), chr(0x1161 + c % 588 // 28)] + ([chr(0x11A7 + c % 28)] if c % 28 else [])
        else:
            o.append(ch.lower())
    return o


def _lev(a, b):
    d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        p, d[0] = d[0], i
        for j, y in enumerate(b, 1):
            p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (x != y))
    return d[-1]


def sound_close(text, tid):
    """문장 안에서 그 용어 별칭과 소리(자모)가 가장 비슷한 부분의 닮은 정도 0~1"""
    s, best = text.replace(" ", ""), 0.0
    for w in NOT_TERM:  # 단어 찾기처럼 일상어(득점권·타이밍 등)는 빼고 봄
        s = s.replace(w.replace(" ", ""), "□")
    for a in BY[tid]["aliases"]:
        a = a.replace(" ", "")
        ja = _jamo(a)
        for L in (len(a) - 1, len(a), len(a) + 1):
            for i in range(0, max(1, len(s) - L + 1)) if L >= 1 else []:
                jb = _jamo(s[i:i + L])
                best = max(best, 1 - _lev(ja, jb) / max(len(ja), len(jb), 1))
    return best


# 학습 쪽 데이터로 정함: 흔든 용어는 96% 통과, 용어 없는 실제 문장은 1.75%만 통과 (평가 경기는 보지 않음)
GATE = 0.65


def combine(kw, llm, text=None, words=None):
    """최종: ◆ 아닌 단어 찾기 결과는 그대로, ◆는 뜻이 하나뿐인 별칭이거나 LLM도 적었을 때만,
    LLM만 적은 것은 문장에 소리가 비슷한 말이 있을 때만 더함 (받아쓰기 오류 복원은 살리고 지어낸 용어는 막음)"""
    words = words or {}
    out = [t for t in kw if t not in CTX or t in llm or words.get(t) in SURE]
    return out + [t for t in llm if t not in out and (text is None or sound_close(text, t) >= GATE)]


def run():
    import gentle  # noqa: F401
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(QWEN)
    tok.padding_side = "left"
    model = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(QWEN, dtype=torch.bfloat16, device_map="cuda"), LORA).eval()
    rows, secs, n = [], 0.0, 0
    for g in TEST:
        segs = json.loads((ROOT / f"eval_cache/{g}/turbo.json").read_text(encoding="utf-8"))
        texts = [s["text"].strip() for s in segs]
        for i in range(0, len(texts), 16):
            batch = texts[i:i + 16]
            ps = [tok.apply_chat_template([{"role": "system", "content": SYS}, {"role": "user", "content": x}], tokenize=False, add_generation_prompt=True) for x in batch]
            enc = tok(ps, return_tensors="pt", padding=True).to("cuda")
            t0 = time.time()
            with torch.no_grad():
                go = model.generate(**enc, max_new_tokens=24, do_sample=False, pad_token_id=tok.pad_token_id)
            secs += time.time() - t0
            n += len(batch)
            for k, row in enumerate(go[:, enc["input_ids"].shape[1]:]):
                x = batch[k]
                hits = find(x)
                kw = [t for t, _ in hits]
                llm = parse(tok.decode(row, skip_special_tokens=True))
                rows.append({"game": g, "idx": i + k, "text": x, "kw": kw, "llm": llm, "final": combine(kw, llm, x, dict(hits))})
        print(g, flush=True)
    diff = [r for r in rows if r["final"] != r["kw"]]
    (OUT / "run_test.json").write_text(json.dumps({"sec_per_sentence": secs / max(1, n), "rows": rows}, ensure_ascii=False, indent=0), encoding="utf-8")
    name = lambda ids: ", ".join(BY[t]["term"] for t in ids) or "-"
    L = ["# 단어 찾기 vs 단어 찾기 + LLM (새 경기 10~14차)", "",
         f"문장 {len(rows)}개 중 결과가 달라진 문장 {len(diff)}개. LLM 처리 시간 문장당 {secs / max(1, n) * 1000:.0f}ms (16문장 묶음).", "",
         "| 경기 | 번호 | 해설 | 단어 찾기 | + LLM |", "|---|---|---|---|---|"]
    for r in diff:
        L.append(f"| {r['game'].replace('test', '')}차 | {r['idx']} | {r['text']} | {name(r['kw'])} | {name(r['final'])} |")
    (ROOT / "docs/설계/LLM보완_비교.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"달라진 문장 {len(diff)} / {len(rows)}, {secs / max(1, n) * 1000:.0f}ms/문장")


if __name__ == "__main__":
    {"data": make_data, "train": train, "run": run}[sys.argv[1]]()
