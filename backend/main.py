"""
RuleCaster 백엔드 (FastAPI)

실행:  cd backend  →  uvicorn main:app --reload --port 8000  →  http://localhost:8000

  GET  /api/health                  각 모듈 사용 가능 여부
  GET  /api/roi | /api/roi/{name}   스코어보드 ROI 설정 조회
  PUT  /api/roi/{name}              ROI 저장 (calibrate.html에서 사용)
  POST /api/videos                  영상(+선택: .srt) 업로드 → 분석 시작
  GET  /api/videos/{id}/frame?t=    특정 시각 프레임(JPEG)
  WS   /ws/videos/{id}              분석 결과 스트림 (step / stt / progress ...)
  POST /api/vlm                     키프레임으로 후보 이벤트 확인 (Claude 비전)
  POST /api/caption                 상황 + 규칙 → 자막 생성 (Claude)
  POST /api/ask                     규칙 질문 → RAG + Claude 답변
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import CAPTION_AI, CAPTION_MODE, FRONTEND_DIR, ROI_DIR, RULEBOOK_DIR, UPLOAD_DIR, USE_CLASSIFIER, USE_VLM
from pipeline import llm
from pipeline.jobs import Job, grab_frames
from pipeline.live import LiveJob
from pipeline.rag import RuleIndex
from pipeline.scoreboard import ocr_available
from pipeline.stt import whisper_available

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
app = FastAPI(title="RuleCaster")
jobs: dict[str, Job] = {}
rule_index = RuleIndex(RULEBOOK_DIR)

SAFE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
caption_stats = {"accepted": 0, "rejected": 0}


@app.on_event("startup")
async def _warmup():
    if CAPTION_AI or USE_VLM or USE_CLASSIFIER:  # LLM을 늘 쓰는 설정일 때만. 아니면 해설 받아쓰기(Whisper)가 GPU를 쓰게 비워 둠
        asyncio.create_task(llm.warmup())  # 로컬 모델이면 미리 GPU에 올려둠 (서버 시작은 막지 않음)


# ---------------- 상태 ----------------
@app.get("/api/health")
def health():
    return {
        "ok": True,
        "llm": llm.status,
        "ocr": ocr_available(),
        "stt": "whisper" if whisper_available() else "srt-only",
        "rulebook_chunks": len(rule_index.chunks),
        "use_vlm": USE_VLM,
        "caption_ai": CAPTION_AI,
        "use_classifier": USE_CLASSIFIER,
        "roi": sorted(p.stem for p in ROI_DIR.glob("*.json")),
    }


# ---------------- ROI ----------------
@app.get("/api/roi")
def list_roi():
    return sorted(p.stem for p in ROI_DIR.glob("*.json"))


@app.get("/api/roi/{name}")
def get_roi(name: str):
    if not SAFE_NAME.match(name) or not (ROI_DIR / f"{name}.json").exists():
        raise HTTPException(404, "ROI 없음")
    return json.loads((ROI_DIR / f"{name}.json").read_text(encoding="utf-8"))


@app.put("/api/roi/{name}")
def put_roi(name: str, roi: dict):
    if not SAFE_NAME.match(name):
        raise HTTPException(400, "이름은 영문/숫자/-/_ 만 가능")
    if "regions" not in roi:
        raise HTTPException(400, "regions 필드가 필요합니다")
    roi["name"] = name
    (ROI_DIR / f"{name}.json").write_text(json.dumps(roi, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"saved": name}


# ---------------- 영상 ----------------
@app.post("/api/videos")
async def upload_video(video: UploadFile = File(...), srt: UploadFile | None = File(None), roi: str = Form("demo")):
    if roi != "auto" and (not SAFE_NAME.match(roi) or not (ROI_DIR / f"{roi}.json").exists()):
        raise HTTPException(400, f"ROI 설정 '{roi}'가 없습니다. calibrate.html에서 먼저 만드세요.")
    suffix = "." + re.sub(r"[^A-Za-z0-9]", "", (video.filename or "v.mp4").rsplit(".", 1)[-1])[:5]
    vid_path = UPLOAD_DIR / f"{uuid.uuid4().hex[:12]}{suffix}"
    with vid_path.open("wb") as f:
        shutil.copyfileobj(video.file, f)
    srt_path = None
    if srt is not None and srt.filename:
        srt_path = vid_path.with_suffix(".srt")
        with srt_path.open("wb") as f:
            shutil.copyfileobj(srt.file, f)

    job = Job(vid_path, srt_path, roi, asyncio.get_running_loop())
    jobs[job.id] = job
    job.start()
    return {"id": job.id, "roi": roi, "srt": bool(srt_path)}


class LocalVideoReq(BaseModel):
    video: str  # 예: "videos/ks4_first5min.mp4" 또는 "tools/out/demo.webm"
    srt: str | None = None
    roi: str = "demo"
    cache: bool = False  # 평가 페이지: 스코어보드 판독값·음성 인식 원문을 캐시해 재사용
    stt_sample: int = 0  # 1 이상이면 음성 인식을 새로 한 번 더 한 별도 표본 (받아쓰기 편차 실험)


# 평가 실험용: 업로드 없이 프로젝트 안의 영상으로 분석 작업 생성 (이 두 폴더만 허용)
LOCAL_VIDEO_DIRS = [(FRONTEND_DIR / "videos").resolve(), (FRONTEND_DIR / "tools" / "out").resolve()]


def _local_file(rel: str) -> Path:
    p = (FRONTEND_DIR / rel).resolve()
    if not any(p.is_relative_to(d) for d in LOCAL_VIDEO_DIRS) or not p.is_file():
        raise HTTPException(400, f"허용되지 않거나 없는 파일: {rel}")
    return p


@app.post("/api/videos/local")
async def local_video(req: LocalVideoReq):
    if req.roi != "auto" and (not SAFE_NAME.match(req.roi) or not (ROI_DIR / f"{req.roi}.json").exists()):
        raise HTTPException(400, f"ROI 설정 '{req.roi}'가 없습니다.")
    job = Job(_local_file(req.video), _local_file(req.srt) if req.srt else None, req.roi, asyncio.get_running_loop(), cache=req.cache, stt_sample=max(0, min(req.stt_sample, 9)))
    jobs[job.id] = job
    job.start()
    return {"id": job.id, "roi": req.roi, "srt": bool(req.srt)}


@app.get("/api/videos/{vid}/frame")
def frame(vid: str, t: float = 0.0, w: int = 1280):
    job = jobs.get(vid)
    if not job:
        raise HTTPException(404, "영상 없음")
    imgs = grab_frames(job.video, [t], width=w)
    if not imgs:
        raise HTTPException(404, "프레임 없음")
    return Response(imgs[0], media_type="image/jpeg")


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    """실시간 화면 공유: 브라우저가 프레임·소리를 보내고, 같은 연결로 분석 결과를 받음 (이 PC에서만 접속)"""
    await ws.accept()
    first = await ws.receive_json()
    roi = first.get("roi", "auto")
    if roi not in ("auto", "none") and (not SAFE_NAME.match(roi) or not (ROI_DIR / f"{roi}.json").exists()):
        await ws.send_json({"type": "error", "message": f"점수판 설정 '{roi}'가 없습니다."})
        await ws.close()
        return
    job = LiveJob(roi, asyncio.get_running_loop())
    _, q = job.subscribe()
    job.start()

    async def pump():
        while True:
            await ws.send_json(await q.get())

    task = asyncio.create_task(pump())
    try:
        while True:
            m = await ws.receive()
            if m.get("type") == "websocket.disconnect":
                break
            if m.get("bytes"):
                job.feed(m["bytes"])
    except WebSocketDisconnect:
        pass
    finally:
        task.cancel()
        job.close()


@app.websocket("/ws/videos/{vid}")
async def ws_video(ws: WebSocket, vid: str):
    await ws.accept()
    job = jobs.get(vid)
    if not job:
        await ws.send_json({"type": "error", "message": "영상 없음"})
        await ws.close()
        return
    backlog, q = job.subscribe()
    try:
        for m in backlog:
            await ws.send_json(m)
        if backlog and backlog[-1].get("type") == "done":
            return
        while True:
            m = await q.get()
            await ws.send_json(m)
            if m.get("type") == "done":
                break
    except WebSocketDisconnect:
        pass
    finally:
        job.subs.discard(q)


# ---------------- AI ----------------
class VlmReq(BaseModel):
    video_id: str
    t: float
    candidates: list[dict]  # [{"id": "balk", "name": "보크"}]
    stt: str = ""


@app.post("/api/vlm")
async def vlm(req: VlmReq):
    job = jobs.get(req.video_id)
    if not job:
        raise HTTPException(404, "영상 없음")
    # 스코어보드가 바뀌기 직전 몇 초가 실제 플레이 장면
    frames = await asyncio.to_thread(grab_frames, job.video, [req.t - 4, req.t - 2, req.t - 0.5])
    res = await llm.confirm_scene(frames, req.candidates, req.stt)
    if not res:
        return {"called": True, "desc": "VLM 응답 없음", "confirms": []}
    ok = res["confirmed"] != "none"
    return {"called": True, "desc": res["description"], "confirms": [res["confirmed"]] if ok else []}


class CaptionReq(BaseModel):
    level: str = "beginner"
    event_id: str
    event_name: str
    conf: float = 0.0
    state_text: str = ""
    prev_text: str = ""
    stt: str = ""
    rule_ref: str = ""
    rule_detail: str = ""
    template: str = ""  # 룰카드 템플릿 자막 (작은 로컬 모델이 핵심을 놓치지 않게 기준으로 제공)
    change_text: str = ""  # 스코어보드 변화를 미리 계산한 사실 문장
    prev_bases: list[bool] = []
    cur_bases: list[bool] = []
    mode: str | None = None  # 평가 실험용: "free" | "compose" | "judge" (없으면 서버 설정)


@app.post("/api/caption")
async def caption(req: CaptionReq):
    chunks = rule_index.search(f"{req.event_name} {req.rule_detail}", k=2)
    ctx = req.model_dump()
    mode = req.mode or (CAPTION_MODE if CAPTION_MODE != "auto" else ("compose" if llm.PROVIDER == "ollama" else "judge"))

    if mode == "compose":
        # AI는 상황 한마디만, 규칙 설명은 검증된 템플릿 문장 그대로
        r = await llm.compose_lead(ctx)
        if r is None:
            raise HTTPException(503, llm.status.get("error") or "자막 생성 실패")
        if r["reject"]:
            caption_stats["rejected"] += 1
            return {"subtitle": req.template, "detail": None, "mode": mode, "verified": False, "raw_lead": r["raw"],
                    "verify": {"reason": r["reject"]}}
        caption_stats["accepted"] += 1
        return {"subtitle": f"{r['lead']} {req.template}".strip(), "detail": None, "mode": mode, "lead": r["lead"],
                "verified": True, "sources": []}

    # free: 자유 생성만 (평가 실험의 비교 기준), judge: 자유 생성 → 룰카드 대조 검증
    res = await llm.caption(ctx, chunks)
    if not res:
        raise HTTPException(503, llm.status.get("error") or "자막 생성 실패")
    if mode == "free":
        return {**res, "mode": mode, "verified": True, "sources": [c["source"] for c in chunks]}
    v = await llm.verify_caption(ctx, res)
    caption_stats["accepted" if v["ok"] else "rejected"] += 1
    return {**res, "mode": mode, "verified": v["ok"], "verify": v, "sources": [c["source"] for c in chunks]}


@app.get("/api/caption/stats")
def caption_stats_view():
    """검증 통과/탈락 누적 수 (평가 실험용)"""
    return caption_stats


class ClassifyReq(BaseModel):
    text: str
    rules: list[dict]  # [{"id": "hbp", "name": "몸에 맞는 공 (사구)"}, ...] — 프론트 룰카드 목록


@app.post("/api/classify")
async def classify(req: ClassifyReq):
    """해설(음성 인식) 문장 → 방금 일어난 규칙 상황 목록 (LLM). 실패하면 빈 목록 대신 503."""
    res = await llm.classify_commentary(req.text[:1500], req.rules)
    if res is None:
        raise HTTPException(503, llm.status.get("error") or "해설 분류 실패")
    return {"rules": res}


class RouteReq(BaseModel):
    question: str
    cards: list[dict]  # [{"id","name"}]


@app.post("/api/route")
async def route(req: RouteReq):
    """질문에 맞는 규칙 카드 고르기 — 설명은 프론트가 카드 문장 그대로 보여 줌 (7B 모델이 규칙을 지어내지 않게)"""
    ids = await llm.route_question(req.question[:300], req.cards)
    if ids is None:
        raise HTTPException(503, llm.status.get("error") or "카드 고르기 실패")
    return {"ids": ids}


class AskReq(BaseModel):
    question: str
    level: str = "beginner"
    state_text: str = ""
    cards: list[dict] = []


@app.post("/api/ask")
async def ask(req: AskReq):
    chunks = rule_index.search(req.question, k=3)
    res = await llm.ask(req.question, req.level, req.state_text, req.cards, chunks)
    if not res:
        raise HTTPException(503, llm.status.get("error") or "답변 생성 실패")
    return res


# ---------------- 프론트엔드 ----------------
@app.middleware("http")
async def no_cache_frontend(request, call_next):
    """개발 중 수정한 JS/CSS가 브라우저 캐시 때문에 반영 안 되는 문제 방지"""
    resp = await call_next(request)
    if not request.url.path.startswith("/api"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


app.mount("/css", StaticFiles(directory=FRONTEND_DIR / "css"), name="css")
app.mount("/js", StaticFiles(directory=FRONTEND_DIR / "js"), name="js")


def _html_with_version(name: str) -> HTMLResponse:
    """js/css 주소 뒤에 ?v=<수정시각>을 붙여, 파일을 고치면 브라우저가 반드시 새로 받게 함."""
    files = list((FRONTEND_DIR / "js").glob("*.js")) + list((FRONTEND_DIR / "css").glob("*.css"))
    ver = int(max(f.stat().st_mtime for f in files))
    html = (FRONTEND_DIR / name).read_text(encoding="utf-8")
    html = re.sub(r'((?:src|href)="(?:js|css)/[^"?]+\.(?:js|css))"', rf'\1?v={ver}"', html)
    return HTMLResponse(html)


@app.get("/")
def index():
    return _html_with_version("index.html")


@app.get("/listen.html")
def listen_page():
    return _html_with_version("listen.html")  # 해설 우선 화면


@app.get("/eval.html")
def eval_page():
    return _html_with_version("eval.html")


@app.get("/eval_legacy.html")
def eval_legacy_page():
    return _html_with_version("eval_legacy.html")  # v3 감지 코드로 같은 데이터를 채점하는 비교 페이지


@app.get("/eval_legacy_v4.html")
def eval_legacy_v4_page():
    return _html_with_version("eval_legacy_v4.html")  # v4 감지 코드 비교 페이지 (5차 시험: v4 vs v5)


@app.get("/eval_legacy_v5.html")
def eval_legacy_v5_page():
    return _html_with_version("eval_legacy_v5.html")  # v5 감지 코드 비교 페이지 (6차 시험: v5 vs v6)


@app.get("/eval_legacy_v6.html")
def eval_legacy_v6_page():
    return _html_with_version("eval_legacy_v6.html")  # v6 감지 코드 비교 페이지 (7차 시험: v6 vs v7)


@app.get("/eval_legacy_v7.html")
def eval_legacy_v7_page():
    return _html_with_version("eval_legacy_v7.html")  # v7 감지 코드 비교 페이지 (8차 시험: v7 vs v8)


@app.get("/eval_legacy_v8.html")
def eval_legacy_v8_page():
    return _html_with_version("eval_legacy_v8.html")  # v8 감지 코드 (8차 시험 당시 버전)


# ---------------- 정답 점검표 (label_check.html) ----------------
# 판정은 사람이 하고, 결과는 eval_results/human_check/<별명>.json 에 저장
EVAL_DIR = FRONTEND_DIR / "eval_results"
HUMAN_DIR = EVAL_DIR / "human_check"


@app.get("/label_check.html")
def label_check_page():
    return _html_with_version("label_check.html")


@app.get("/api/labelcheck-items")
def labelcheck_items():
    return json.loads((EVAL_DIR / "label_check_items.json").read_text(encoding="utf-8"))


@app.get("/api/labelcheck/{reviewer}")
def labelcheck_get(reviewer: str):
    if not SAFE_NAME.match(reviewer):
        raise HTTPException(400, "별명은 영문/숫자/-/_ 만 가능")
    p = HUMAN_DIR / f"{reviewer}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"answers": {}, "added": []}


@app.put("/api/labelcheck/{reviewer}")
def labelcheck_put(reviewer: str, body: dict):
    if not SAFE_NAME.match(reviewer):
        raise HTTPException(400, "별명은 영문/숫자/-/_ 만 가능")
    if not isinstance(body.get("answers"), dict) or not isinstance(body.get("added"), list):
        raise HTTPException(400, "answers, added 필드가 필요합니다")
    HUMAN_DIR.mkdir(parents=True, exist_ok=True)
    tmp = HUMAN_DIR / f"{reviewer}.json.tmp"
    tmp.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(HUMAN_DIR / f"{reviewer}.json")  # 쓰다 끊겨도 이전 저장본이 남도록
    return {"saved": reviewer, "n": len(body["answers"])}


# 점검표에서 시험 영상을 재생하기 위한 경로 (서버는 127.0.0.1에만 열림 — 개인 PC 안에서만)
if (FRONTEND_DIR / "videos").is_dir():
    app.mount("/videos", StaticFiles(directory=FRONTEND_DIR / "videos"), name="videos")


@app.get("/calibrate.html")
def calibrate():
    return _html_with_version("calibrate.html")
