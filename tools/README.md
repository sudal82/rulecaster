# tools/

학습·평가·데이터 준비 스크립트입니다. 서로 `import`로 불러 쓰기 때문에 한 폴더에 두었습니다.
대부분 `python -X utf8 tools\<이름>.py ...` 로 실행하고, 각 파일 맨 위 설명에 사용법이 있습니다.

## 학습

| 파일 | 하는 일 |
|---|---|
| `exp_llm_commentary.py` | 해설 문장 → 상황 분류 LoRA(Qwen2.5-1.5B) 학습·평가, 7B 퓨샷 비교, 확신 기준 고르기, 시드 투표 |
| `silver_rs.py` | 정규시즌 경기 실제 해설에 자동 정답 붙이기 (점수판 장면 × 해설 해석이 맞는 문장만) |
| `prep_rs.py` | 정규시즌 경기 받아쓰기·점수판 읽기 (자동 정답 재료) |
| `commentary_data.py`, `commentary_data2.py` | LoRA 학습용으로 직접 쓴 해설 문장 |
| `train_commentary.py` | 해설 문장 분류기 (자모 n-gram + 로지스틱 회귀, LLM 비교용 기준선) |
| `train_scoreboard.py`, `train_plays.py` | 점수판 변화 → 상황 확률 신경망 (2026 경기 기록으로 학습) |
| `make_pa_table.py`, `check_pbp.py`, `engine_scores.py` | 경기 기록을 타석 단위 학습표로 만들기·검사 |
| `export_model.py`, `export_commentary.py` | 학습한 모델을 브라우저용 `js/*.js`로 내보내기 |

## 평가

| 파일 | 하는 일 |
|---|---|
| `score_listen.py` | 해설만으로 감지한 결과 채점 (개발 12구간, 정답 −25~+10초, F1) |
| `score_fusion.py` | 해설 + 점수판을 합친 결과 채점 |
| `score_situation.py` | 지금 상황 설명(주자·아웃) 채점 |
| `run_test10.py` ~ `run_test14.py` | 새 경기 시험 10~14차 (실행 전 정답 고정) |
| `exp_llm_qa.py` | 입문자 질문 40개: 키워드 vs LLM 카드 고르기, LLM 단독 vs RAG 답변 |
| `bench_stt.py` | 실시간 조건 받아쓰기 비교 (Whisper 모델별) |
| `compare_round6.py` | 6회 반복학습 전후 비교 |

## 그 밖에

| 파일 | 하는 일 |
|---|---|
| `build_portable.py` | 설치 없이 여는 시연용 한 파일 HTML 만들기 → `시연/` |
| `make_demo_video.py` | 합성 테스트 영상·자막·점수판 위치 만들기 |
| `make_label_check.py` | 정답 점검표(`label_check.html`) 자료 만들기 |
| `redump_steps.py`, `scan_hr.py` | 점수판 결과 다시 만들기, 홈런 그래픽 시각 찾기 |
| `gentle.py` | 긴 작업을 PC에 부담 적게 돌리기 (우선순위 낮춤, CPU 제한, 쉬어 가기) |
