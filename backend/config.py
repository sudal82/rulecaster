"""환경 설정 — 환경변수로 덮어쓸 수 있습니다."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# backend/.env 파일이 있으면 읽어서 환경변수로 등록 (이미 설정된 값은 덮어쓰지 않음)
_env = BASE_DIR / ".env"
if _env.exists():
    for line in _env.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
FRONTEND_DIR = BASE_DIR.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
ROI_DIR = DATA_DIR / "roi"
RULEBOOK_DIR = DATA_DIR / "rulebook"  # KBO 야구규칙 텍스트(.txt/.md)를 넣으면 RAG 검색 대상이 됨

# 평가용 캐시: 프레임별 스코어보드 판독값 + 음성 인식 원문 (같은 영상을 다시 분석하지 않고 재생)
#   스코어보드 판독 코드(scoreboard.py)·ROI·샘플링 설정이 바뀌면 자동으로 새로 분석
CACHE_DIR = DATA_DIR / "cache"

for d in (UPLOAD_DIR, ROI_DIR, RULEBOOK_DIR, CACHE_DIR):
    d.mkdir(parents=True, exist_ok=True)

# LLM 제공자: "anthropic"(Claude API) | "ollama"(내 PC의 로컬 모델) | "auto"
#   auto = ANTHROPIC_API_KEY가 있으면 Claude, 없으면 로컬 Ollama
LLM_PROVIDER = os.getenv("RULECASTER_LLM", "auto")

# Claude 모델 (자막·VLM·Q&A 공통)
LLM_MODEL = os.getenv("RULECASTER_MODEL", "claude-opus-5-5")
LLM_EFFORT = os.getenv("RULECASTER_EFFORT", "low")  # 자막은 속도가 중요 → low

# 로컬 모델 (Ollama). 이미지도 읽을 수 있는 비전 모델이어야 VLM 기능이 동작합니다.
OLLAMA_URL = os.getenv("RULECASTER_OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("RULECASTER_OLLAMA_MODEL", "qwen2.5vl:7b")

# AI 자막 생성 방식
#   compose : AI는 '지금 상황' 한마디만 쓰고, 규칙 설명은 검증된 룰카드 문장을 그대로 붙임 → 규칙 환각 원천 차단
#             (로컬 7B 모델 기본값. 7B 모델은 자막 검증기로도 신뢰도가 낮았음: 점검 6건 중 2건 정답)
#   judge   : AI가 자막 전체를 자유롭게 쓰고, 두 번째 호출(LLM-as-judge)이 룰카드와 대조해 통과/탈락 판정
#             (Claude 같은 큰 모델용 기본값. 탈락하면 템플릿 자막 유지)
#   auto    : 로컬이면 compose, Claude면 judge
CAPTION_MODE = os.getenv("RULECASTER_CAPTION_MODE", "auto")
# 자막 앞 AI 한마디 — 실제 중계(WC 1차전)에서 "생일 선보에 삽질!"처럼 틀리거나 부적절한 말이 나와 기본 꺼짐.
# 상황 설명은 점수판 사실로 만들고(js/explain.js), AI는 질문하기에서 규칙 근거로 답함
CAPTION_AI = os.getenv("RULECASTER_CAPTION_AI", "0") == "1"

# 영상 처리
SAMPLE_FPS = float(os.getenv("RULECASTER_SAMPLE_FPS", "2"))  # 초당 분석 프레임 수
STABLE_FRAMES = int(os.getenv("RULECASTER_STABLE_FRAMES", "2"))  # 상태가 N프레임 연속 같아야 확정
# 이 시간(초) 안에 연달아 일어난 스코어보드 변화는 한 플레이로 보고 합침 (그래픽이 칸별로 따로 갱신되는 문제)
# (스코어보드가 보이는 시간만 셈. 변화 확정 후 4초 동안 다음 변화가 없으면 한 플레이로 확정)
MERGE_WINDOW = float(os.getenv("RULECASTER_MERGE_WINDOW", "4"))

# 보조 모듈 사용 여부 — 실제 중계 평가 3번 모두 VLM은 성능을 떨어뜨렸고(오감지), LLM 해설 분류기는 이득이 없었음
# → 기본은 끔. 실험할 때만 1로 (평가 페이지는 설정과 관계없이 모드별로 직접 호출)
USE_VLM = os.getenv("RULECASTER_VLM", "0") == "1"
USE_CLASSIFIER = os.getenv("RULECASTER_CLASSIFIER", "0") == "1"
WHISPER_MODEL = os.getenv("RULECASTER_WHISPER", "small")
# 실시간 해설 듣기용: 더 정확한 large-v3-turbo를 받아 두었으면 그것 (GPU가 없으면 small로 바꿈). 저장 영상 분석은 기존 캐시와 맞게 small 유지
_TURBO = FRONTEND_DIR / "data_ext" / "whisper-large-v3-turbo"
# 용어를 잘못 받아쓴 곳을 고쳐 다시 가르친 turbo가 있으면 그것을 먼저 씀 (tools/whisper_lora.py)
_TURBO_FT = Path(os.getenv("RULECASTER_WHISPER_FT", "D:/rulecaster_data/models/whisper-turbo-ft"))
LIVE_WHISPER = os.getenv("RULECASTER_LIVE_WHISPER") or next((str(p) for p in (_TURBO_FT, _TURBO) if (p / "model.bin").exists()), WHISPER_MODEL)
