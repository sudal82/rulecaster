/**
 * 해설 우선 화면 (listen.html) — 듣기 → 상황 인지 → 설명
 *  - ▶ 시연 보기 : 직접 쓴 가상 중계 대본을 브라우저 음성으로 읽어 줌 (인터넷·서버 없이 동작)
 *  - 🎤 마이크   : 크롬 음성 인식(Web Speech, 한국어)으로 주변의 실제 해설을 들음 (인터넷 필요, 서버 불필요)
 *  - 📺 중계 탭  : 화면 공유로 탭 소리를 받아 내 PC의 Whisper로 받아씀 (서버 필요)
 */
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (t) => t.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const sit = Situation.create();
  let L = Listener.create({ board: false });
  const log = [];
  let t0 = performance.now(), mode = null, lines = [];
  const now = () => (performance.now() - t0) / 1000;
  const fmt = (t) => `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(Math.floor(t % 60)).padStart(2, "0")}`;

  /* ---------- 화면 ---------- */
  function showHeard(text, { interim = false, word = null } = {}) {
    const old = lines.slice(-1)[0];
    let cur = esc(text);
    if (word) cur = cur.replace(esc(word), `<mark>${esc(word)}</mark>`);
    $("#heard").innerHTML = `${old && !interim ? `<span class="old">${esc(old)}</span>` : ""}<span class="${interim ? "ing" : ""}">${cur}</span>`;
    $("#s1").classList.add("lit");
    clearTimeout(showHeard.k);
    showHeard.k = setTimeout(() => $("#s1").classList.remove("lit"), 1500);
  }
  function showEvent(e) {
    const r = RULES[e.type];
    $("#sit").textContent = e.variant ? `${r.name.split(" ")[0]} (${e.variant})` : r.name;
    $("#sitx").textContent = e.src === "board" ? `점수판에서 알아챘어요${e.sitText ? ` · ${e.sitText}` : ""}` : `${e.sitText ? `들은 상황: ${e.sitText} · ` : ""}근거: “${e.quote}”${e.ml ? " (소리가 비슷해서 알아챔)" : ""}`;
    $("#line").textContent = (e.variant && Situation.VARIANT[e.variant]) || Situation.LINE[e.type] || r.beginner.detail;
    $("#extra").textContent = e.extra || "";
    $("#detail").textContent = r.beginner.detail;
    $("#ref").textContent = `근거: ${r.ref}`;
    for (const id of ["#s2", "#s3"]) {
      $(id).classList.add("lit");
      setTimeout(() => $(id).classList.remove("lit"), 5000);
    }
  }
  function renderLog() {
    $("#log").innerHTML = log.map((e, i) => `<li><button data-i="${i}"><span class="t">${fmt(e.t)}</span><span class="n">${esc(RULES[e.type].name)}</span><div class="q">${e.src === "board" ? "점수판" : `“${esc(e.quote)}”`}</div></button></li>`).reverse().join("");
  }
  $("#log").onclick = (ev) => {
    const b = ev.target.closest("button");
    if (b) showEvent(log[+b.dataset.i]);
  };

  /* ---------- 지금 경기 상황 (무사·풀카운트 등) — 점수판이 보이면 점수판, 아니면 들은 해설로 ---------- */
  let nowKey = "";
  function renderNow(src) {
    const x = Situation.explain(sit.get());
    const key = x.title + x.items.map((i) => i.text).join();
    if (key === nowKey) return;
    nowKey = key;
    $("#nowT").textContent = x.title || "아직 몰라요";
    $("#nowSrc").textContent = x.title ? (src === "board" ? "· 점수판" : "· 해설에서 들음") : "";
    $("#nowL").innerHTML = x.items.map((i) => `<li>${esc(i.text)} <span class="r">(${esc(RULES[i.card].ref)})</span></li>`).join("");
    $("#nowBox").classList.add("lit");
    clearTimeout(renderNow.k);
    renderNow.k = setTimeout(() => $("#nowBox").classList.remove("lit"), 2500);
  }

  /* ---------- 핵심: 해설 한 문장 → 상황 → 설명 ---------- */
  function hear(text, t = now(), end = t + 2) {
    text = text.trim();
    if (!text) return null;
    sit.hear(Commentary.clean(text));
    renderNow("voice");
    const before = { ...sit.get() }, sitText = sit.text();
    const es = L.seg({ start: t, end, at: now(), text });
    const last = es[es.length - 1];
    showHeard(text, { word: last && text.includes(last.word) ? last.word : null });
    lines.push(text);
    for (const e of es) {
      e.sitText = sitText;
      e.extra = Situation.extra(e.type, before);
      sit.after(e.type);
      log.push(e);
      setTimeout(() => renderNow("voice"), 3500);
    }
    // 한 번에 둘이면 차례로 (예: 삼진 → 4초 뒤 공수교대)
    es.forEach((e, i) => (i ? setTimeout(() => log.includes(e) && showEvent(e), 4000 * i) : showEvent(e)));
    if (es.length) renderLog();
    return last || null;
  }

  /* ---------- 점수판 보조 (중계 탭) ---------- */
  const boardText = (s) => `${s.inning}회${s.half === "top" ? "초" : "말"} ${["무사", "1사", "2사"][s.outs] || ""} · ${basesText(s)}`;
  function showBoard(list) {
    for (const e of list) {
      e.sitText = e.state ? boardText(e.state) : "";
      e.extra = e.prev && e.state && e.prev !== e.state ? Explain.why(e.type, e.state, e.prev).split("\n").pop() : "";
      log.push(e);
      log.sort((a, b) => a.t - b.t);
      showEvent(e);
      renderLog();
    }
  }
  setInterval(() => mode === "tab" && showBoard(L.tick(now())), 400);

  /* ---------- 입력 공통 ---------- */
  let stopFn = null;
  function setMode(m, stop = null) {
    if (stopFn) {
      const f = stopFn;
      stopFn = null;
      f();
    }
    mode = m;
    stopFn = stop;
    for (const [id, k] of [["#demoBtn", "demo"], ["#micBtn", "mic"], ["#tabBtn", "tab"]]) $(id).classList.toggle("on", m === k);
    $("#demoBtn").textContent = m === "demo" ? "■ 시연 멈추기" : "▶ 시연 보기";
    $("#micBtn").textContent = m === "mic" ? "■ 듣기 멈추기" : "🎤 해설 듣기 (마이크)";
    $("#tabBtn").textContent = m === "tab" ? "■ 듣기 멈추기" : "📺 중계 탭 듣기";
    $("#dot").classList.toggle("live", !!m);
    if (m) {
      t0 = performance.now();
      L = Listener.create({ board: m === "tab" && $("#boardOn").checked });
      sit.reset();
      nowKey = "";
      renderNow();
      log.length = 0;
      lines = [];
      renderLog();
    }
  }
  const msg = (t) => ($("#msg").textContent = t);

  /* ---------- ▶ 시연 (직접 쓴 가상 중계) ---------- */
  const SCRIPT = [
    "7회말 블루스의 공격이 시작됩니다. 무사 주자 없는 상황입니다.",
    "지난 타석에서는 삼진 두 개를 당했던 선수인데요.",
    "풀카운트에서 바깥쪽, 볼넷입니다! 선두 타자가 출루합니다.",
    "무사 주자 1루, 번트 자세를 잡습니다.",
    "번트를 댔습니다! 희생번트 성공, 주자는 2루로 갑니다.",
    "1사 주자 2루. 여기서는 안타 하나가 필요한 상황이죠.",
    "때렸습니다, 좌중간을 가릅니다! 적시 2루타! 2루 주자 홈으로 들어옵니다.",
    "투수가 흔들리고 있어요. 초구에 팔에 맞았습니다. 몸에 맞는 볼!",
    "1사 주자 1·2루. 높이 떴습니다, 심판이 인필드 플라이를 선언합니다!",
    "2사 주자 1·2루, 볼카운트 투볼 투스트라이크.",
    "헛스윙 삼진! 위기를 막아 냅니다. 이렇게 이닝 종료.",
    "8회초 레드의 공격입니다. 1사 주자 1루.",
    "땅볼, 유격수 잡아서 2루에, 다시 1루로! 병살타입니다!",
    "8회말, 무사 주자 3루. 외야로 큰 타구, 우익수 잡았고 3루 주자 홈으로! 희생플라이입니다.",
    "9회초 투아웃 주자 만루. 큽니다, 담장을 넘어갑니다! 만루 홈런!",
  ];
  function startDemo() {
    let i = 0, alive = true, timer = null;
    const synth = window.speechSynthesis;
    setMode("demo", () => {
      alive = false;
      clearTimeout(timer);
      synth && synth.cancel();
      msg("시연을 멈췄어요.");
    });
    msg("직접 쓴 가상 중계예요. 두 번째 문장처럼 지난 기록을 말하는 해설에는 반응하지 않아요.");
    const voice = synth && synth.getVoices().find((v) => v.lang.startsWith("ko"));
    const next = () => {
      if (!alive) return;
      if (i >= SCRIPT.length) {
        setMode(null);
        msg("시연이 끝났어요. 다시 보려면 ▶ 시연 보기를 누르세요.");
        return;
      }
      const text = SCRIPT[i++];
      showHeard(text, { interim: true });
      let done = false;
      const fin = () => {
        if (done || !alive) return;
        done = true;
        clearTimeout(timer);
        hear(text);
        timer = setTimeout(next, 2600);
      };
      if (voice) {
        const u = new SpeechSynthesisUtterance(text);
        u.voice = voice;
        u.lang = "ko-KR";
        u.rate = 1.05;
        u.onend = fin;
        u.onerror = fin;
        synth.speak(u);
        timer = setTimeout(fin, 3000 + text.length * 220); // 음성이 끝났다는 신호가 안 올 때
      } else timer = setTimeout(fin, 900 + text.length * 70);
    };
    next();
  }

  /* ---------- 🎤 마이크 (크롬 음성 인식) ---------- */
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  function startMic() {
    const rec = new SR();
    rec.lang = "ko-KR";
    rec.continuous = true;
    rec.interimResults = true;
    let alive = true, spoken = "";
    setMode("mic", () => {
      alive = false;
      rec.stop();
      msg("듣기를 멈췄어요.");
    });
    msg("듣고 있어요. 중계 소리가 마이크에 들리게 해 주세요. (크롬 음성 인식은 소리를 구글 서버로 보내 받아써요)");
    rec.onresult = (ev) => {
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const text = ev.results[i][0].transcript.trim();
        if (ev.results[i].isFinal) {
          hear(text);
          spoken = "";
        } else if (text !== spoken) {
          spoken = text;
          const d = Commentary.detect(text);
          // 말이 끝나기 전이라도 결과를 또렷이 말했으면 바로 설명
          if (d && d.conf >= 0.9) hear(text);
          else showHeard(text, { interim: true });
        }
      }
    };
    rec.onerror = (e) => {
      if (e.error === "not-allowed" || e.error === "service-not-allowed") {
        msg("마이크 사용이 막혀 있어요. 주소창의 마이크 표시를 눌러 허용해 주세요.");
        alive = false;
        setMode(null);
      } else if (e.error === "network") msg("음성 인식에 인터넷이 필요해요.");
    };
    rec.onend = () => alive && rec.start(); // 조용하면 끊기므로 이어서 들음
    rec.start();
  }

  /* ---------- 📺 중계 탭 (서버의 Whisper) ---------- */
  async function startTab(stream = null) {
    const v = $("#tab");
    v.hidden = false;
    let s = null, turbo = false;
    try {
      s = await LiveInput.start({
        roi: $("#boardOn").checked ? "auto" : "none", video: v, stream,
        onMessage: (m) => {
          if (m.type === "source" && m.model === "turbo") turbo = true, L.setMl(false);
          else if (m.type === "stt") hear(m.text, m.start, m.end);
          else if (m.type === "step") {
            L.step({ t: m.t, since: m.since, state: m.state });
            sit.board(m.state);
            renderNow("board");
          } else if (m.type === "kgraphic") L.kgraphic(m.t);
          else if (m.type === "hrgraphic") {
            const e = L.hrgraphic(m.t);
            if (e) showBoard([e]);
          } else if (m.type === "roi") msg("해설을 듣고, 점수판도 함께 보고 있어요.");
          else if (m.type === "error") msg(`⚠ ${m.message}`);
        },
        onEnd: () => {
          v.hidden = true;
          if (mode === "tab") setMode(null);
        },
      });
    } catch (e) {
      v.hidden = true;
      msg(e.name === "NotAllowedError" ? "화면 공유를 취소했어요." : `⚠ ${e.message} (서버가 켜져 있어야 해요)`);
      return;
    }
    setMode("tab", () => s.stop());
    if (turbo) L.setMl(false);
    msg(s.hasAudio ? "중계 탭의 해설을 듣고 있어요. 설명은 보통 몇 초 뒤에 나와요." : "⚠ 소리가 공유되지 않았어요. 다시 누르고 ‘탭 오디오 공유’를 켜 주세요.");
  }

  /* ---------- 질문하기 (카드 문장으로만 답함) ---------- */
  // 서버가 있으면 LLM이 질문을 읽고 카드를 고름 (풀어 쓴 질문 20개 중 키워드 4개 → LLM 15개, 실험 2). 답 문장은 카드 문장 그대로
  const llmRoute = async (q, cards) => {
    if (!location.protocol.startsWith("http")) return null;
    try {
      const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 12000);
      const r = await fetch("/api/route", { method: "POST", headers: { "Content-Type": "application/json" }, signal: ctl.signal,
        body: JSON.stringify({ question: q, cards: Object.entries(cards).map(([id, c]) => ({ id, name: c.name, detail: (c.detail || (c.beginner || {}).detail || "").slice(0, 60) })) }) });
      clearTimeout(timer);
      return r.ok ? ((await r.json()).ids || [])[0] || null : null;
    } catch (e) {
      return null;
    }
  };
  $("#qf").onsubmit = async (ev) => {
    ev.preventDefault();
    const q = $("#q").value.trim();
    if (!q) return;
    const cards = { ...RULES, ...GLOSSARY }, flat = q.replace(/\s/g, "");
    let id = null;
    if (/방금|지금|아까|이번|왜 저|뭐야\?*$/.test(q) && log.length && !Object.values(cards).some((r) => [...(r.keywords || []), ...(r.ask || [])].some((k) => flat.includes(k.replace(/\s/g, "")) && !/아웃|왜/.test(k)))) id = log[log.length - 1].type;
    if (!id && location.protocol.startsWith("http")) {
      $("#ans").textContent = "질문을 읽는 중이에요…";
      id = await llmRoute(q, cards);
    }
    if (!id) {
      let best = 0;
      for (const [k, r] of Object.entries(cards))
        for (const w of [r.name.split(" ")[0].split("(")[0], ...(r.keywords || []), ...(r.ask || [])])
          if (w && flat.includes(w.replace(/\s/g, "")) && w.length > best) ((best = w.length), (id = k));
    }
    const r = id && cards[id], e = id && [...log].reverse().find((x) => x.type === id);
    $("#ans").textContent = r ? `📘 ${r.name} (${r.ref})\n${r.detail || r.beginner.detail}${e ? `\n\n▶ ${fmt(e.t)} “${e.quote}”${e.extra ? `\n${e.extra}` : ""}` : ""}` : "그 질문에 맞는 규칙을 찾지 못했어요. 규칙 이름으로 물어봐 주세요.";
  };

  /* ---------- 시작 ---------- */
  $("#demoBtn").onclick = () => (mode === "demo" ? setMode(null) : startDemo());
  $("#micBtn").onclick = () => (mode === "mic" ? setMode(null) : startMic());
  $("#tabBtn").onclick = () => (mode === "tab" ? setMode(null) : startTab());
  if (!SR) {
    $("#micBtn").disabled = true;
    $("#micBtn").title = "크롬이나 엣지에서 쓸 수 있어요";
  }
  if (!location.protocol.startsWith("http") || typeof LiveInput === "undefined") {
    $("#tabBtn").disabled = true;
    $("#tabBtn").title = "서버와 함께 열었을 때 쓸 수 있어요";
  } else
    fetch("/api/health").then((r) => r.ok || Promise.reject()).catch(() => {
      $("#tabBtn").disabled = true;
      $("#tabBtn").title = "서버와 함께 열었을 때 쓸 수 있어요";
    });
  if (window.speechSynthesis) speechSynthesis.getVoices();

  // 시험용
  window.__listen = { hear, startTab, SCRIPT, log, L: () => L };
  const q = new URLSearchParams(location.search);
  if (q.get("sim")) {
    const v = document.createElement("video");
    v.src = q.get("sim");
    v.currentTime = +(q.get("from") || 0);
    window.__sim = v;
    v.play().then(() => startTab(v.captureStream())).catch((e) => msg(`재생하려면 화면을 한 번 누르세요 (${e.message})`));
  }
})();
