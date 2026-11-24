/**
 * 백엔드 클라이언트
 * index.html을 파일로 직접 열거나 백엔드가 꺼져 있으면 모든 기능이 오프라인 데모로 동작합니다.
 */
const Api = (() => {
  let health = null;
  let failures = 0;

  async function json(url, opts = {}) {
    const r = await fetch(url, opts);
    if (!r.ok) {
      let msg = r.statusText;
      try {
        msg = (await r.json()).detail || msg;
      } catch {}
      throw new Error(msg);
    }
    return r.json();
  }

  const post = (url, body) =>
    json(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  async function init() {
    if (location.protocol === "file:") return null;
    try {
      health = await json("/api/health");
    } catch {
      health = null;
    }
    return health;
  }

  return {
    init,
    get health() {
      return health;
    },
    get online() {
      return !!health;
    },
    /** LLM이 명시적으로 실패 상태가 아니면 시도 */
    get llmUsable() {
      return !!health && health.llm.state !== "error";
    },
    /** 한 번 실패로 AI를 끄지 않음: 연속 3번 실패해야 '오류' 처리 (실제 영상 테스트에서 일시적 실패 1번에 전부 꺼졌음) */
    markLlmError(message) {
      failures++;
      if (health && failures >= 3) health.llm = { ...health.llm, state: "error", error: message };
    },
    markLlmOk() {
      failures = 0;
      if (health && health.llm.state === "error") health.llm = { ...health.llm, state: "ok", error: null };
    },
    /** 오류 상태일 때 주기적으로 서버 상태를 다시 확인해 복구되면 AI 기능을 다시 켬 */
    async refreshHealth() {
      if (!health) return null;
      try {
        const h = await json("/api/health");
        if (h.llm.state !== "error") failures = 0;
        health = h;
      } catch {}
      return health;
    },

    async upload(videoFile, srtFile, roi) {
      const fd = new FormData();
      fd.append("video", videoFile);
      if (srtFile) fd.append("srt", srtFile);
      fd.append("roi", roi);
      return json("/api/videos", { method: "POST", body: fd });
    },

    openLocal: (video, roi) => post("/api/videos/local", { video, roi, cache: true }),
    stream(videoId, onMessage) {
      const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/videos/${videoId}`);
      ws.onmessage = (e) => onMessage(JSON.parse(e.data));
      return ws;
    },

    vlm: (videoId, t, candidates, stt) => post("/api/vlm", { video_id: videoId, t, candidates, stt }),
    caption: (ctx) => post("/api/caption", ctx),
    /** 해설 문장 → [{id, quote}] (LLM 분류기). 룰카드 목록을 함께 보내 선택지를 맞춤 */
    classify: (text) =>
      post("/api/classify", { text, rules: Object.entries(RULES).filter(([, r]) => !r.basic).map(([id, r]) => ({ id, name: r.name })) }).then((r) => r.rules),
    /** 질문 → 맞는 카드 id (LLM은 고르기만 함) */
    route: (question, cards) => post("/api/route", { question, cards }).then((r) => r.ids),
    ask: (question, level, stateText, cards) => post("/api/ask", { question, level, state_text: stateText, cards }),
  };
})();
