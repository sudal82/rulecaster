# RuleCaster — 실시간 야구 룰 해설 자막

야구 중계 화면의 **스코어보드 상태 + 해설 음성 + (필요할 때만) 장면 분석**을 합쳐
지금 일어난 규칙 상황을 감지하고, 시청자 수준에 맞는 자막으로 알려주는 서비스입니다.

## 실행 방법

### A. 오프라인 데모 (설치 없음)
`index.html`을 브라우저로 열면 가상 경기 데모 피드로 동작합니다.

### B. 백엔드 포함 (실제 영상 분석 + Claude)
```bash
cd backend
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pip install rapidocr onnxruntime  # (선택) 점수·이닝 숫자 OCR
pip install faster-whisper        # (선택) 해설 음성 인식
copy .env.example .env            # .env 안의 ANTHROPIC_API_KEY= 뒤에 키 입력 (또는 환경변수로 설정)
uvicorn main:app --port 8000
```
→ http://localhost:8000 접속. 오른쪽 위에 `백엔드 · LLM · OCR · STT` 상태가 표시됩니다.

> Windows에서 경로가 너무 길면 `pip install`이 실패할 수 있습니다. 프로젝트를 `C:\dev\rulecaster` 같은 짧은 경로에 두세요.
> API 키를 나중에 설정했다면 서버를 재시작하세요 (LLM 실패 상태가 초기화됨).

### C. 테스트 영상으로 전체 흐름 확인
```bash
python tools/make_demo_video.py
```
`tools/out/demo.webm` + `demo.srt`가 생성되고 ROI `demo`가 등록됩니다.
메인 화면의 **🎬 영상 불러오기**에서 두 파일을 **같이** 선택하세요.

### D. 실제 중계 영상 쓰기
1. **ROI 보정** 페이지에서 영상을 열고 스코어보드의 각 요소(B·S·O 점, 주자, 초/말, 점수, 이닝)를 드래그로 지정 → 저장
2. 메인 화면에서 ROI를 선택하고 영상(+있다면 해설 자막 .srt)을 불러오기
3. .srt가 없으면 faster-whisper가 영상 음성을 직접 인식합니다

### E. 실시간 중계 보면서 쓰기
1. 크롬에서 중계가 나오는 탭을 열고, 다른 탭에서 http://localhost:8000 접속
2. **📺 실시간 중계 보기** → 중계 탭 선택 + **탭 오디오 공유** 켜기
3. 점수판 모양은 자동으로 찾음. 중계 영상이 화면에 꽉 차지 않으면 **영상 영역 맞추기**로 영상 부분을 드래그
4. 보통 3~10초 뒤에 설명이 나옴 (점수판 확정 + 해설 받아쓰기 시간)

저장 영상을 바로 여는 주소: `http://localhost:8000/?video=videos/이름.mp4` (점수판 자동)

## 구조
```
index.html / calibrate.html     메인 화면 / 스코어보드 ROI 보정 화면
js/rules.js                     룰카드 DB (입문/중급 자막, 상세 설명, 예고 조건, 키워드)
js/engine.js                    이벤트 감지 (상태 변화 + 해설 키워드) · VLM 게이트 · 예고 자막
js/api.js                       백엔드 클라이언트
js/app.js                       재생 루프, 데모/라이브 피드, 자막·로그·룰카드·질문
js/mockFeed.js                  오프라인 데모 피드
js/plays.js · plays_model.js    기본 플레이(안타·홈런·아웃) 설명, 기록으로 배운 확률
js/explain.js                   점수판 사실로 만드는 장면 설명 ("왜 이 규칙인지")
js/glossary.js                  질문하기용 기초 용어
js/live.js                      실시간 화면 공유 (화면·소리 → 백엔드)

backend/main.py                 FastAPI (REST + WebSocket), 프론트 정적 서빙
backend/pipeline/scoreboard.py  ROI 기반 스코어보드 인식 (불빛 = 픽셀 판별, 숫자 = OCR)
backend/pipeline/stt.py         .srt 또는 faster-whisper
backend/pipeline/jobs.py        영상 분석 작업 + 결과 스트리밍, 점수판 모양 자동 선택
backend/pipeline/live.py        실시간 입력 (화면 공유)
backend/pipeline/llm.py         Claude: 자막 생성 / 키프레임 확인(VLM) / 규칙 Q&A
backend/pipeline/rag.py         규칙서 검색 (data/rulebook/*.txt|md)
backend/data/roi/*.json         방송사별 스코어보드 좌표

tools/make_demo_video.py        합성 테스트 영상·자막·ROI 생성
```

## 파이프라인
```
[영상] ─ 2fps ─> 스코어보드 인식 ─(상태가 2프레임 연속 같을 때만 확정)─> step ─┐
   └──────────> STT(.srt / whisper) ─────────────────────────────> stt ──┤ WebSocket
                                                                         ▼
[브라우저]  재생 시각 + 2.5초 지연(해설 대기) → Engine 감지
             ├─ 신뢰도 0.4~0.8 → POST /api/vlm (직전 4초 키프레임 3장 → Claude 비전)
             ├─ 신뢰도 ≥ 0.6  → 템플릿 자막 즉시 표시
             │                  → POST /api/caption (룰카드 + 규칙서 발췌 → Claude) → AI 자막으로 교체
             ├─ 스코어보드 변화 없이 해설에만 규칙 키워드 → '해설 전용 이벤트'로 처리 (예: 2S 이후 파울)
             └─ 현재 상태만으로 예고 자막 (인필드플라이·낫아웃·태그업 조건 등)
```

## 로컬 모델로 실행 (API 키 없이)
`.env`에 ANTHROPIC_API_KEY가 비어 있으면 자동으로 내 PC의 로컬 모델(Ollama)을 씁니다.
```bash
winget install Ollama.Ollama     # 또는 ollama.com에서 설치
ollama pull qwen2.5vl:7b         # 이미지도 읽는 모델, 약 6GB (GPU 8GB에서 동작 확인)
```
- 서버가 켜질 때 모델을 GPU에 미리 올려두므로 자막 한 개당 약 5~7초가 걸립니다.
- 다른 모델을 쓰려면 `.env`에 `RULECASTER_OLLAMA_MODEL=gemma3:4b`처럼 지정하세요.
- 강제로 고르려면 `RULECASTER_LLM=ollama` 또는 `RULECASTER_LLM=anthropic`.

## AI 자막 환각 대응 (자막 생성 방식)
| 방식 | 동작 | 기본값 |
|---|---|---|
| `compose` | AI는 '상황 한마디'(20자)만 쓰고, 규칙 설명은 검증된 룰카드 문장을 그대로 붙임. 스코어보드 변화를 사실 문장으로 미리 계산해 주고, 'N루 주자/N루로'가 스코어보드와 다르면 버림 | 로컬 모델 |
| `judge` | AI가 자막 전체를 자유롭게 쓰고, 두 번째 호출(LLM-as-judge)이 룰카드와 대조. 모순되거나 설명이 없으면 템플릿 자막 유지 | Claude |

`.env`의 `RULECASTER_CAPTION_MODE=compose|judge|auto`로 바꿀 수 있고, 통과/탈락 누적 수는 `GET /api/caption/stats`에서 볼 수 있습니다.
로컬 7B 모델은 검증기로 써 보니 점검 6건 중 2건만 맞혀서, 로컬에서는 compose를 기본으로 했습니다 (자세한 기록은 PROGRESS.md).

## Claude 설정
- 모델: `claude-opus-5-5` (환경변수 `RULECASTER_MODEL`로 변경 가능)
- 자막은 속도가 중요해 `effort=low` (`RULECASTER_EFFORT`)
- 응답은 JSON 스키마로 강제(structured outputs)
- 안전 정책으로 거절될 때 다른 모델이 이어받는 서버 측 fallback 사용
- 어떤 이유로든 실패하면 룰카드 템플릿 자막으로 자동 대체

## 규칙서 RAG
`backend/data/rulebook/`에 KBO 공식 야구규칙을 텍스트(.txt/.md)로 넣고 서버를 재시작하면
자막 생성과 질문 답변에 관련 조항이 함께 들어갑니다. (지금은 한글 2-gram 검색 — 임베딩으로 바꿔 비교 실험하기 좋습니다)

> 규칙 조항 번호는 참고용이며, KBO 공식 야구규칙 최신판으로 검증이 필요합니다.
> 중계 영상은 학습·시연 용도로만 사용하세요.
