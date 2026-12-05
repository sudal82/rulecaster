"""
LLM 호출 (자막 생성 / VLM 장면 확인 / 규칙 Q&A)

제공자 두 가지 — config.LLM_PROVIDER
  - anthropic : Claude API. ANTHROPIC_API_KEY 필요.
                응답 JSON 스키마 강제(structured outputs), 거절 시 서버 측 fallback.
  - ollama    : 내 PC에서 돌리는 로컬 비전 모델 (키 불필요, 무료, 오프라인).
                Ollama의 format(JSON 스키마) 기능으로 같은 형식의 응답을 받음.
실패하면 None을 돌려주고, 프론트는 룰카드 템플릿 자막으로 자동 대체합니다.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import urllib.error
import urllib.request

import anthropic

from config import LLM_EFFORT, LLM_MODEL, LLM_PROVIDER, OLLAMA_MODEL, OLLAMA_URL

log = logging.getLogger(__name__)


def _resolve_provider() -> str:
    if LLM_PROVIDER != "auto":
        return LLM_PROVIDER
    return "anthropic" if os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN") else "ollama"


PROVIDER = _resolve_provider()
_client: anthropic.AsyncAnthropic | None = None
status = {
    "provider": PROVIDER,
    "model": LLM_MODEL if PROVIDER == "anthropic" else OLLAMA_MODEL,
    "state": "untested",
    "error": None,
}


def _get_client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(timeout=30.0, max_retries=1)
    return _client


async def _json_call(system: str, content, schema: dict, max_tokens: int = 4000) -> dict | None:
    if PROVIDER == "ollama":
        return await _ollama_json_call(system, content, schema)
    try:
        resp = await _get_client().beta.messages.create(
            model=LLM_MODEL,
            max_tokens=max_tokens,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": LLM_EFFORT, "format": {"type": "json_schema", "schema": schema}},
        )
    except anthropic.AuthenticationError as e:
        status.update(state="error", error="인증 실패 — ANTHROPIC_API_KEY를 확인하세요")
        log.warning("LLM auth error: %s", e)
        return None
    except anthropic.RateLimitError:
        log.warning("LLM rate limited")
        return None
    except anthropic.APIStatusError as e:
        status.update(state="error", error=f"API 오류 {e.status_code}: {e.message}")
        log.warning("LLM API error: %s", e)
        return None
    except anthropic.APIConnectionError as e:
        status.update(state="error", error="네트워크 연결 실패")
        log.warning("LLM connection error: %s", e)
        return None
    except Exception as e:  # 자격 증명 없음 등
        status.update(state="error", error=str(e))
        log.warning("LLM error: %s", e)
        return None

    if resp.stop_reason == "refusal":
        log.info("LLM refused: %s", resp.stop_details)
        return None
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        log.warning("LLM returned non-JSON: %r", text[:200])
        return None
    status.update(state="ok", error=None)
    return data


# ---------------- 로컬 모델 (Ollama) ----------------
def _ollama_post(payload: dict) -> dict:
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/chat", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    # 첫 호출은 모델을 GPU에 올리느라 오래 걸릴 수 있음
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())


async def warmup():
    """서버 시작 시 로컬 모델을 GPU에 미리 올려 첫 자막 지연(수십 초)을 없앰."""
    if PROVIDER != "ollama":
        return
    try:
        await asyncio.to_thread(_ollama_post, {"model": OLLAMA_MODEL, "messages": [], "keep_alive": "2m", "stream": False})
        status.update(state="ok", error=None)
        log.info("로컬 모델 준비 완료: %s", OLLAMA_MODEL)
    except urllib.error.HTTPError as e:
        status.update(state="error", error=f"모델 '{OLLAMA_MODEL}'이 없습니다 — `ollama pull {OLLAMA_MODEL}`" if e.code == 404 else f"Ollama 오류 {e.code}")
    except Exception:
        status.update(state="error", error="Ollama가 실행 중이 아닙니다 (http://localhost:11434)")


async def _ollama_json_call(system: str, content, schema: dict) -> dict | None:
    # Claude 형식의 content(텍스트/이미지 블록 목록)를 Ollama 형식(텍스트 + images)으로 변환
    if isinstance(content, str):
        text, images = content, []
    else:
        text = "\n".join(b["text"] for b in content if b["type"] == "text")
        images = [b["source"]["data"] for b in content if b["type"] == "image"]
    user = {"role": "user", "content": text}
    if images:
        user["images"] = images
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "system", "content": system}, user],
        "format": schema,  # JSON 스키마로 출력 형식 강제
        "stream": False,
        # temperature 0: 같은 입력이면 같은 판단 (실제 영상 테스트에서 VLM 판단이 실행마다 달랐음)
        # num_predict·repeat_penalty: 같은 구절을 무한 반복하다 중단되는 현상 방지
        "options": {"temperature": 0, "num_predict": 400, "repeat_penalty": 1.15},
        "keep_alive": "2m",
    }
    try:
        try:
            resp = await asyncio.to_thread(_ollama_post, payload)
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="ignore")[:200]
            if e.code != 500 or "repeat" not in body:
                raise urllib.error.HTTPError(e.url, e.code, body, e.headers, None) from e
            # 반복 루프에 빠졌으면 약간의 무작위성을 줘서 한 번 더 시도
            log.info("Ollama 반복 루프 → 재시도")
            payload["options"] = {**payload["options"], "temperature": 0.4}
            resp = await asyncio.to_thread(_ollama_post, payload)
        data = json.loads(resp["message"]["content"])
    except urllib.error.HTTPError as e:
        body = e.msg if isinstance(e.msg, str) else ""
        if e.code == 404:
            status.update(state="error", error=f"모델 '{OLLAMA_MODEL}'이 없습니다 — `ollama pull {OLLAMA_MODEL}`")
        log.warning("Ollama HTTP error: %s %s", e.code, body[:200])
        return None  # 일시적 오류는 서비스 상태를 '오류'로 바꾸지 않음
    except urllib.error.URLError as e:
        status.update(state="error", error="Ollama가 실행 중이 아닙니다 (http://localhost:11434)")
        log.warning("Ollama connection error: %s", e)
        return None
    except (json.JSONDecodeError, KeyError) as e:
        log.warning("Ollama returned unexpected output: %s", e)
        return None
    except Exception as e:
        status.update(state="error", error=str(e))
        log.warning("Ollama error: %s", e)
        return None
    status.update(state="ok", error=None)
    return data


# ---------------- 자막 생성 ----------------
CAPTION_SYSTEM = """너는 야구 중계 화면에 띄울 '규칙 해설 자막'을 쓰는 작가다.
- 감지된 상황과 제공된 규칙 근거만 사용하고, 근거에 없는 사실은 지어내지 마라.
- [기본 자막]의 핵심 의미(규칙이 왜 적용되는지)는 반드시 유지하고, 지금 상황에 맞게 더 자연스럽고 구체적으로 다듬어라.
- subtitle: 한국어 한 문장, 45자 이내. 지금 화면의 상황(카운트·주자·아웃)을 반영해서 '왜 그렇게 되는지'를 알려준다.
- detail: 2문장 이내 보충 설명.
- 입문자 수준이면 전문 용어를 풀어 쓰고, 중급자 수준이면 조건과 예외를 간결하게 짚는다."""

CAPTION_SCHEMA = {
    "type": "object",
    "properties": {"subtitle": {"type": "string"}, "detail": {"type": "string"}},
    "required": ["subtitle", "detail"],
    "additionalProperties": False,
}


async def caption(ctx: dict, rulebook: list[dict]) -> dict | None:
    lines = [
        f"[시청자 수준] {'입문자' if ctx.get('level') == 'beginner' else '중급자'}",
        f"[직전 상태] {ctx.get('prev_text', '-')}",
        f"[현재 상태] {ctx.get('state_text', '-')}",
        f"[해설 음성] \"{ctx.get('stt', '')}\"",
        f"[감지된 상황] {ctx['event_name']} (신뢰도 {ctx.get('conf', 0):.0%})",
        f"[룰카드] {ctx.get('rule_ref', '')} — {ctx.get('rule_detail', '')}",
    ]
    if ctx.get("template"):
        lines.append(f"[기본 자막] {ctx['template']}")
    for c in rulebook:
        lines.append(f"[규칙서 발췌: {c['source']}] {c['text'][:500]}")
    return await _json_call(CAPTION_SYSTEM, "\n".join(lines), CAPTION_SCHEMA, max_tokens=2000)


# ---------------- 조립형 자막 (compose 모드) ----------------
# AI는 규칙을 설명하지 않고 '지금 상황' 한마디만 씀. 규칙 설명은 룰카드 문장을 그대로 사용.
COMPOSE_SYSTEM = """너는 야구 중계 자막의 '상황 한마디'만 쓰는 작가다.
- lead: 방금 일어난 일을 지금 경기 상황(아웃·주자·점수)에 맞춰 20자 이내의 자연스러운 한국어 감탄문으로 말한다.
- 사실은 [스코어보드 변화]와 [현재 상태]에 적힌 것만 쓴다. 주자 이동은 [스코어보드 변화]의 표현을 그대로 따른다.
- 규칙의 조건이나 이유는 절대 쓰지 마라. 규칙 설명은 뒤에 따로 붙는다.
- 해설 문장을 그대로 베끼지 말고, 선수 이름·구종 등 주어지지 않은 사실은 지어내지 마라.
예) "2아웃 1·3루, 밀어내기 볼넷!" / "동점을 만드는 희생플라이!" / "1아웃 1·2루에서 내야 뜬공!\""""

COMPOSE_SCHEMA = {
    "type": "object",
    "properties": {"lead": {"type": "string"}},
    "required": ["lead"],
    "additionalProperties": False,
}


async def compose_lead(ctx: dict) -> dict | None:
    """반환: {"lead": 통과한 한마디 또는 None, "raw": 모델 원문, "reject": 탈락 사유 또는 None}. 모델 호출 실패 시 None."""
    content = "\n".join(
        [
            f"[감지된 상황] {ctx['event_name']}",
            f"[스코어보드 변화] {ctx.get('change_text') or '-'}",
            f"[현재 상태] {ctx.get('state_text', '-')}",
            f"[해설 음성] \"{ctx.get('stt', '')}\"",
        ]
    )
    res = await _json_call(COMPOSE_SYSTEM, content, COMPOSE_SCHEMA, max_tokens=500)
    if not res:
        return None
    lead = res["lead"].strip().strip('"')
    out = {"lead": None, "raw": lead, "reject": None}
    evidence = " ".join([ctx.get("event_name", ""), ctx.get("change_text", ""), ctx.get("stt", ""), ctx.get("state_text", "")])
    # 너무 길면 규칙 설명까지 늘어놓았을 가능성 → 사용하지 않음
    if not (0 < len(lead) <= 30):
        out["reject"] = "길이 초과 또는 빈 응답"
    elif not bases_consistent(lead, ctx.get("prev_bases") or [], ctx.get("cur_bases") or []):
        out["reject"] = "주자 위치가 스코어보드와 다름"
    elif not events_supported(lead, evidence):
        out["reject"] = "근거 없는 사건 단어"
    else:
        out["lead"] = lead
    return out


# 상황 한마디에 자주 지어내는 '사건' 단어 — 근거(감지 이벤트·스코어보드 변화·해설)에 없으면 버림
# (실제 영상 테스트에서 1회 인필드플라이에 "끝내기 투구!"라고 쓴 사례)
EVENT_WORDS = {
    "끝내기": ["끝내기"], "홈런": ["홈런", "넘어갑니다", "넘어"], "역전": ["역전"], "동점": ["동점"],
    "병살": ["병살", "더블플레이"], "삼진": ["삼진"], "도루": ["도루"], "실책": ["실책", "에러"],
    "안타": ["안타", "적시타"], "2루타": ["2루타"], "3루타": ["3루타"], "득점": ["득점", "홈인", "들어옵니다"],
    "만루": ["만루"], "볼넷": ["볼넷"], "결승": ["결승"],
}


def events_supported(text: str, evidence: str) -> bool:
    for word, proofs in EVENT_WORDS.items():
        if word in text and not any(p in evidence for p in proofs):
            return False
    return True


def bases_consistent(text: str, prev: list, cur: list) -> bool:
    """규칙 기반 사실 확인: 'N루 주자'는 직전에 그 자리에 주자가 있어야 하고,
    'N루로/N루까지/N루에'로 간 곳은 지금 주자가 있어야 함. (예: '2루 주자가 1루로' 같은 오류 차단)"""
    import re

    if len(prev) != 3 or len(cur) != 3:
        return True
    for m in re.finditer(r"([123])루\s*주자", text):
        if not prev[int(m.group(1)) - 1]:
            return False
    for m in re.finditer(r"([123])루(?:로|까지|에)", text):
        if not cur[int(m.group(1)) - 1]:
            return False
    return True


# ---------------- 자막 검증 (judge 모드, 환각 방지) ----------------
# 생성된 자막을 '정답 근거'(룰카드 + 템플릿 자막)와 비교해 판정하는 LLM-as-judge.
# 통과하지 못하면 프론트는 AI 자막 대신 템플릿 자막을 그대로 보여줍니다.
VERIFY_SYSTEM = """너는 야구 규칙 해설 자막의 사실 검증관이다. [규칙 근거]만을 정답으로 삼아 [검사할 자막]을 판정한다.
1) reason: 규칙 근거의 핵심 사실과 자막의 주장을 한 문장씩 비교해 적는다.
2) contradicts: 자막이 규칙 근거와 반대되는 말을 하거나(누가/무엇이 바뀜), 조건을 틀리게 말하거나, 근거에 없는 규칙 사실을 지어내면 true.
3) explains_rule: 자막(subtitle+detail)이 단순히 상황만 말하지 않고, 그 규칙이 무엇인지 또는 왜 그렇게 되는지를 설명하면 true.
애매하면 contradicts=true로 판정한다 (틀린 자막을 내보내는 것보다 기본 자막을 쓰는 편이 낫다)."""

VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "contradicts": {"type": "boolean"},
        "explains_rule": {"type": "boolean"},
    },
    "required": ["reason", "contradicts", "explains_rule"],
    "additionalProperties": False,
}


async def verify_caption(ctx: dict, cap: dict) -> dict:
    """반환: {"ok": bool, "reason": str, "contradicts": bool, "explains_rule": bool}"""
    content = "\n".join(
        [
            f"[상황] {ctx['event_name']} — {ctx.get('state_text', '')}",
            f"[규칙 근거] {ctx.get('rule_detail', '')}",
            f"[규칙 근거 - 기본 자막] {ctx.get('template', '')}",
            f"[검사할 자막] subtitle: {cap.get('subtitle', '')} / detail: {cap.get('detail', '')}",
        ]
    )
    res = await _json_call(VERIFY_SYSTEM, content, VERIFY_SCHEMA, max_tokens=1500)
    if not res:  # 검증 자체가 실패하면 안전하게 탈락 처리
        return {"ok": False, "reason": "검증 응답 없음", "contradicts": True, "explains_rule": False}
    res["ok"] = (not res["contradicts"]) and res["explains_rule"]
    return res


# ---------------- VLM 장면 확인 ----------------
VLM_SYSTEM = """너는 야구 중계 장면 판독 보조다. 시간순 키프레임을 보고, 주어진 후보 중 실제로 일어난 것을 고른다.
- 먼저 description에 프레임에서 실제로 보이는 것(선수 위치·동작, 공, 심판 제스처)만 한국어 한 문장으로 쓴다.
- 후보마다 적힌 '결정적 장면'이 프레임에 분명히 보일 때만 그 후보를 고른다.
- 비슷해 보이기만 하거나, 다른 플레이일 가능성이 있거나, 확신이 없으면 반드시 "none"을 고른다.
  (틀리게 확인하는 것이 확인하지 않는 것보다 훨씬 나쁘다)"""

# 후보별로 화면에서 확인해야 할 결정적 장면 (VLM이 '그럴듯하면 예'라고 답하는 경향을 줄이기 위함)
VISUAL_CUES = {
    "infield_fly": "내야수가 내야 지역에서 높이 뜬 공 아래에 자리를 잡고 있음 (심판이 손을 위로 들기도 함)",
    "sac_bunt": "타자가 방망이를 휘두르지 않고 공에 살짝 대는 번트 자세, 이후 내야수가 공을 잡아 송구",
    "hbp": "투구가 타자의 몸에 맞고 타자가 아파하거나 1루로 걸어감",
    "balk": "주자가 있는 상황에서 투수가 투구 동작 중 멈추고 심판이 보크를 선언함",
    "wild_pitch": "공이 포수 앞에서 튀어 뒤로 빠지고 포수가 공을 쫓아감",
    "passed_ball": "포수가 잡을 수 있는 공을 놓쳐 공이 뒤로 빠짐",
    "dropped_third_strike": "헛스윙 직후 포수가 공을 놓치고 타자가 1루로 달림",
    "force_out": "수비수가 공을 든 채 베이스를 밟고, 주자는 아직 그 베이스에 도착하지 않음",
    "double_play": "수비수가 연속으로 두 베이스에서 주자를 아웃시킴",
    "sac_fly": "외야수가 뜬공을 잡은 뒤 3루 주자가 홈으로 달림",
    "tag_up": "뜬공 포구 후 주자가 베이스를 밟았다가 다음 베이스로 출발함",
    "stolen_base": "투구와 동시에 주자가 다음 베이스로 달리고 포수가 송구함",
}


async def confirm_scene(frames: list[bytes], candidates: list[dict], stt: str) -> dict | None:
    content: list[dict] = []
    for i, jpg in enumerate(frames):
        content.append({"type": "text", "text": f"키프레임 {i + 1}/{len(frames)}"})
        content.append(
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.standard_b64encode(jpg).decode()}}
        )
    cand_text = "\n".join(
        f"- {c['id']}({c['name']}): 결정적 장면 = {VISUAL_CUES.get(c['id'], '해당 플레이가 화면에 분명히 보임')}" for c in candidates
    )
    content.append({"type": "text", "text": f"후보:\n{cand_text}\n해설 음성: \"{stt}\"\n어떤 후보의 결정적 장면이 보이는가? 없으면 none."})
    schema = {
        "type": "object",
        "properties": {
            "description": {"type": "string"},  # 근거를 먼저 쓰고 판단하도록 순서 배치
            "confirmed": {"type": "string", "enum": [c["id"] for c in candidates] + ["none"]},
        },
        "required": ["description", "confirmed"],
        "additionalProperties": False,
    }
    return await _json_call(VLM_SYSTEM, content, schema, max_tokens=2000)


# ---------------- 해설 분류기 ----------------
# 키워드 일치 대신 LLM이 해설 문장 전체를 읽고 '방금 일어난' 규칙 상황을 고름.
# held-out 평가에서 음성 인식이 야구 용어를 비슷한 발음의 다른 단어로 적어 키워드가 하나도 안 맞은 문제 대응.
CLASSIFY_SYSTEM = """너는 야구 중계 해설을 읽고, 방금 일어난 플레이가 어떤 규칙 상황인지 고르는 분류기다.
- 입력은 자동 음성 인식 결과라서 야구 용어가 발음이 비슷한 엉뚱한 단어로 적혀 있는 경우가 많다
  (받침·모음이 바뀌거나, 숫자/한글이 바뀌거나, 띄어쓰기가 달라짐). 발음과 앞뒤 문맥으로 원래 야구 용어를 추정하라.
- 해설이 '지금 이 플레이'에서 일어났다고 말하는 상황을 고른다. 과거 기록 언급("오늘 벌써 두 개째"), 가정("~하게 된다면"), 일반론은 고르지 않는다.
- 각 선택마다 근거가 된 해설 구절을 그대로 quote에 적는다. 해당하는 것이 없으면 빈 목록."""

# 규칙별 한 줄 설명과 해설에서 흔히 쓰는 표현 (일반적인 야구 중계 표현, 특정 영상의 오인식 사례는 넣지 않음)
RULE_HINTS = {
    "strikeout": "삼진 — 스트라이크 3개로 타자 아웃. '삼진', '헛스윙 삼진', '루킹 삼진', '삼진을 잡아냈다'",
    "dropped_third_strike": "낫아웃 — 삼진인데 포수가 공을 놓쳐 타자가 1루로 뜀",
    "foul": "파울 — 타구가 파울 지역으로",
    "foul_two_strike": "2스트라이크 이후 파울 — '커트해낸다', '파울로 걷어낸다'",
    "walk": "볼넷 — 볼 4개로 타자 1루. '볼넷', '포볼', '걸어 나간다', '스트레이트 볼넷'",
    "hbp": "몸에 맞는 공(사구) — 투구가 타자 몸에 맞아 1루. '몸에 맞는 볼', '몸에 맞는 공', '사구', '데드볼', '공에 맞았다'",
    "infield_fly": "인필드플라이 — 1·2루 상황 내야 뜬공에 심판이 타자 아웃 선언",
    "balk": "보크 — 투수 반칙 동작으로 주자 진루. '보크'",
    "tag_up": "태그업 — 뜬공 포구 후 주자가 베이스를 밟고 출발",
    "sac_fly": "희생플라이 — 외야 뜬공 아웃 사이 3루 주자 득점",
    "stolen_base": "도루 — 주자가 투구 틈에 다음 베이스로 뛰어 성공. '도루', '스틸', '훔친다'",
    "double_play": "병살 — 한 플레이에 아웃 2개. '병살', '더블플레이', '두 개를 잡아낸다'",
    "sac_bunt": "희생번트 — 번트로 타자는 아웃, 주자 진루. '번트', '희생번트'",
    "wild_pitch": "폭투 — 투구가 뒤로 빠져 주자 진루. '폭투', '공이 뒤로 빠졌다', '포수가 못 잡았다', '빠트렸다'",
    "force_out": "포스아웃 — 진루 의무 주자를 베이스 터치로 아웃",
    "pitch_clock": "피치클락 위반 — 시간 초과로 볼/스트라이크 자동 부여",
    "abs": "ABS — 자동 볼 판정 시스템 판정 언급",
    "inning_end": "3아웃 공수교대 — '이닝 종료', '공수교대', '세 타자로 끝냈다'",
}


async def classify_commentary(text: str, rules: list[dict]) -> list[dict] | None:
    ids = [r["id"] for r in rules]
    schema = {
        "type": "object",
        "properties": {
            "rules": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"quote": {"type": "string"}, "id": {"type": "string", "enum": ids}},
                    "required": ["quote", "id"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["rules"],
        "additionalProperties": False,
    }
    options = "\n".join(f"- {r['id']}: {RULE_HINTS.get(r['id'], r['name'])}" for r in rules)
    res = await _json_call(CLASSIFY_SYSTEM, f"[고를 수 있는 규칙]\n{options}\n\n[해설 (음성 인식)]\n{text}", schema, max_tokens=800)
    if res is None:
        return None
    # 근거 구절이 실제 해설에 없는 선택은 버림 (지어낸 근거 방지)
    squash = lambda s: "".join(s.split())
    return [r for r in res["rules"] if r["quote"] and squash(r["quote"])[:6] in squash(text)]


# ---------------- 규칙 Q&A ----------------
ASK_SYSTEM = """너는 야구 규칙을 친절하게 설명하는 도우미다.
- 제공된 룰카드와 규칙서 발췌를 근거로 답하고, 근거가 부족하면 모른다고 말한다.
- 지금 경기 상황이 주어지면 그 상황에 빗대어 설명한다.
- 4문장 이내로 답한다."""

ASK_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}, "sources": {"type": "array", "items": {"type": "string"}}},
    "required": ["answer", "sources"],
    "additionalProperties": False,
}


ROUTE_SYSTEM = """야구 초보의 질문을 읽고, 답이 들어 있을 규칙 카드 하나를 고른다.
- 카드 목록에 있는 id만 쓴다. 맞는 카드가 없거나 야구 규칙 질문이 아니면 "none"."""


async def route_question(question: str, cards: list[dict]) -> list[str] | None:
    ids = [c["id"] for c in cards]
    schema = {"type": "object", "properties": {"id": {"type": "string", "enum": ids + ["none"]}}, "required": ["id"], "additionalProperties": False}
    listing = "\n".join(f"- {c['id']}: {c['name']}" + (f" — {c['detail'][:60]}" if c.get("detail") else "") for c in cards)
    res = await _json_call(ROUTE_SYSTEM, f"[카드 목록]\n{listing}\n[질문] {question}", schema, max_tokens=200)
    if res is None:
        return None
    return [res["id"]] if res.get("id") in ids else []


async def ask(question: str, level: str, state_text: str, cards: list[dict], rulebook: list[dict]) -> dict | None:
    parts = [f"[시청자 수준] {'입문자' if level == 'beginner' else '중급자'}", f"[현재 경기 상황] {state_text or '없음'}"]
    for c in cards:
        parts.append(f"[룰카드: {c.get('name')} / {c.get('ref')}] {c.get('detail')}")
    for c in rulebook:
        parts.append(f"[규칙서 발췌: {c['source']}] {c['text'][:700]}")
    parts.append(f"[질문] {question}")
    return await _json_call(ASK_SYSTEM, "\n".join(parts), ASK_SCHEMA, max_tokens=3000)
