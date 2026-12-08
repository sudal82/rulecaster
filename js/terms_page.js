/**
 * 실시간 야구 용어 사전 화면 (terms.html)
 *   배치: 좌상 중계 영상 · 우상 문자 해설 · 우하 용어 설명 · 최하단 질문하기
 *   해설 한 문장 → 문자 해설에 한 줄 → 용어 캐치(TermCatch) → 용어 설명 창 맨 위에 카드
 *   입력: 시연(직접 쓴 가상 해설) · 마이크(크롬 음성 인식) · 중계 탭(서버의 Whisper)
 */
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const MAX_LINES = 200, MAX_TERMS = 40;
  const byId = TermCatch.byId;
  let catcher = TermCatch.create({ cooldown: 30 });
  let t0 = performance.now(), mode = null, ingLi = null;
  const log = []; // 잡은 용어 {id, t, text}
  const now = () => (performance.now() - t0) / 1000;
  const fmt = (t) => `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
  const msg = (t) => ($("#msg").textContent = t);

  /* ---------- 문자 해설 (잡은 용어에 밑줄, 누르면 설명) ---------- */
  function marked(text) {
    let cur = esc(text);
    const hits = TermCatch.find(text).sort((a, b) => b.word.length - a.word.length);
    // 같은 용어의 다른 이름도 모두 표시 ("볼넷으로 걸어 나갑니다"의 볼넷·걸어 나갑니다)
    const words = [...new Set(hits.flatMap((h) => byId[h.id].aliases.map((a) => a.replace(/\s/g, ""))))]
      .filter((w) => text.replace(/\s/g, "").includes(w)).sort((a, b) => b.length - a.length);
    const idOf = Object.fromEntries(hits.flatMap((h) => byId[h.id].aliases.map((a) => [a.replace(/\s/g, ""), h.id])));
    for (const h of words.map((w) => ({ id: idOf[w], word: w }))) {
      const w = esc(h.word.replace(/\s/g, ""));
      const re = new RegExp([...w].map((c) => c.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s*"), "g");
      // 이미 표시한 부분(긴 이름) 안은 건드리지 않음 ("솔로 홈런" 안의 "홈런")
      cur = cur.split(/(\u0000[^\u0001]*\u0001)/).map((part, k) => (k % 2 ? part : part.replace(re, (m) => `\u0000${h.id}\u0002${m}\u0001`))).join("");
    }
    return cur.replace(/\u0000([a-z_]+)\u0002/g, '<mark data-id="$1">').replace(/\u0001/g, "</mark>");
  }
  // 사용자가 위로 올려 읽는 중이 아니면 항상 마지막 줄을 보여 줌
  let stick = true;
  $("#textScroll").addEventListener("scroll", (e) => {
    const b = e.target;
    stick = b.scrollHeight - b.scrollTop - b.clientHeight < 40;
  });
  function addLine(text, { interim = false } = {}) {
    const box = $("#textScroll"), atEnd = stick;
    if (!ingLi) {
      ingLi = document.createElement("li");
      $("#lines").append(ingLi);
      $("#textEmpty").hidden = true;
    }
    ingLi.innerHTML = `<span class="t">${fmt(now())}</span><span class="${interim ? "ing" : ""}">${interim ? esc(text) : marked(text)}</span>`;
    if (!interim) ingLi = null;
    while ($("#lines").children.length > MAX_LINES) $("#lines").firstElementChild.remove();
    if (atEnd) box.scrollTop = box.scrollHeight;
  }
  $("#lines").onclick = (ev) => {
    const m = ev.target.closest("mark");
    if (m) showTerm(m.dataset.id, { open: true });
  };

  /* ---------- 용어 설명 창 (새 용어가 맨 위, 누르면 자세히) ---------- */
  function termCard(id, { open = false } = {}) {
    const t = byId[id];
    const li = document.createElement("li");
    li.className = "term new";
    li.dataset.id = id;
    li.innerHTML = `<button aria-expanded="${open}"><div class="w">${esc(t.term)}<small>${fmt(now())}</small></div><div class="e">${esc(t.easy)}</div><div class="m"${open ? "" : " hidden"}>${t.more ? esc(t.more) + "<br>" : ""}근거: ${esc(t.source)}</div></button>`;
    li.querySelector("button").onclick = (ev) => {
      const m = li.querySelector(".m"), b = ev.currentTarget;
      m.hidden = !m.hidden;
      b.setAttribute("aria-expanded", String(!m.hidden));
    };
    setTimeout(() => li.classList.remove("new"), 2500);
    return li;
  }
  function showTerm(id, { open = false } = {}) {
    const list = $("#terms");
    list.querySelector(`li[data-id="${id}"]`)?.remove(); // 같은 용어는 맨 위로 올림
    list.prepend(termCard(id, { open }));
    while (list.children.length > MAX_TERMS) list.lastElementChild.remove();
    list.parentElement.scrollTop = 0;
    $("#termEmpty").hidden = true;
  }

  /* ---------- 핵심: 해설 한 문장 → 문자 해설 → 용어 설명 ---------- */
  function hear(text, { interim = false } = {}) {
    text = text.trim();
    if (!text) return [];
    addLine(text, { interim });
    const hits = catcher.fresh(text, now()); // 중간 결과에서도 잡아 빠르게 띄움, 같은 용어는 30초 안에 다시 안 띄움
    hits.forEach((h) => {
      showTerm(h.id);
      log.push({ id: h.id, t: now(), text });
    });
    return hits;
  }

  /* ---------- 질문하기 ---------- */
  // 1) 질문에 사전 용어가 있으면 그 용어  2) "방금/아까"면 마지막으로 나온 용어  3) 서버가 있으면 LLM이 사전에서 고름
  // 답 문장은 사전 문장 그대로 (규정집 RAG는 나중에 여기 붙임)
  const say = (cls, html) => {
    const d = document.createElement("div");
    d.className = cls;
    d.innerHTML = html;
    $("#chat").append(d);
    $("#chat").scrollTop = $("#chat").scrollHeight;
    return d;
  };
  async function llmPick(q) {
    if (!location.protocol.startsWith("http")) return null;
    try {
      const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 12000);
      const r = await fetch("/api/route", {
        method: "POST", headers: { "Content-Type": "application/json" }, signal: ctl.signal,
        body: JSON.stringify({ question: q, cards: TERMS.terms.map((t) => ({ id: t.id, name: t.term, detail: t.easy.slice(0, 60) })) }),
      });
      clearTimeout(timer);
      return r.ok ? ((await r.json()).ids || [])[0] || null : null;
    } catch (e) {
      return null;
    }
  }
  $("#qf").onsubmit = async (ev) => {
    ev.preventDefault();
    const q = $("#q").value.trim();
    if (!q) return;
    $("#q").value = "";
    say("q", esc(q));
    let id = (TermCatch.find(q)[0] || {}).id || null;
    if (!id && /방금|아까|지금|이번|저거|그거/.test(q) && log.length) id = log[log.length - 1].id;
    let wait = null;
    if (!id && location.protocol.startsWith("http")) {
      wait = say("a", "질문을 읽는 중…");
      id = await llmPick(q);
    }
    const t = id && byId[id];
    const html = t
      ? `<b>${esc(t.term)}</b>\n${esc(t.easy)}${t.more ? "\n" + esc(t.more) : ""}<span class="s">근거: ${esc(t.source)}</span>`
      : "사전에서 맞는 용어를 찾지 못함. 용어 이름을 넣어 다시 물어봐 주세요.";
    if (wait) wait.innerHTML = html;
    else say("a", html);
    if (t) showTerm(id, { open: true });
  };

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
    for (const [id, k, on, off] of [["#demoBtn", "demo", "시연 멈추기", "시연 보기"], ["#micBtn", "mic", "듣기 멈추기", "마이크로 듣기"], ["#tabBtn", "tab", "듣기 멈추기", "중계 탭 듣기"]]) {
      $(id).classList.toggle("on", m === k);
      $(id).textContent = m === k ? on : off;
    }
    $("#dot").classList.toggle("live", !!m);
    if (m) {
      t0 = performance.now();
      catcher = TermCatch.create({ cooldown: 30 });
      log.length = 0;
      ingLi = null;
      $("#lines").innerHTML = "";
      $("#terms").innerHTML = "";
      $("#textEmpty").hidden = $("#termEmpty").hidden = false;
    }
  }

  /* ---------- 시연 (직접 쓴 가상 해설) ---------- */
  const SCRIPT = [
    "7회말 홈팀의 공격, 선두 타자가 타석에 들어섭니다.",
    "볼카운트 3볼 2스트라이크, 풀카운트까지 왔습니다.",
    "바깥쪽 빠지는 공, 볼넷으로 걸어 나갑니다.",
    "무사 1루, 타자가 번트 자세를 잡습니다.",
    "보내기 번트 성공, 1사 2루가 됩니다.",
    "투수가 2루 쪽으로 견제구를 하나 던져 봅니다.",
    "때렸습니다, 좌중간 적시타! 주자 홈인합니다.",
    "1사 1·2루에서 높이 뜬 공, 인필드 플라이가 선언됩니다.",
    "땅볼, 유격수에서 2루, 다시 1루로, 병살타로 이닝이 끝납니다.",
    "8회초 마운드에는 마무리 투수가 올라옵니다.",
  ];
  function startDemo() {
    let i = 0, alive = true, timer = null;
    const synth = window.speechSynthesis;
    setMode("demo", () => {
      alive = false;
      clearTimeout(timer);
      synth && synth.cancel();
      msg("시연을 멈춤.");
    });
    msg("직접 쓴 가상 해설을 읽어 주는 중.");
    const voice = synth && synth.getVoices().find((v) => v.lang.startsWith("ko"));
    const next = () => {
      if (!alive) return;
      if (i >= SCRIPT.length) {
        setMode(null);
        msg("시연 끝.");
        return;
      }
      const text = SCRIPT[i++];
      addLine(text, { interim: true });
      let done = false;
      const fin = () => {
        if (done || !alive) return;
        done = true;
        clearTimeout(timer);
        hear(text);
        timer = setTimeout(next, 2400);
      };
      if (voice) {
        const u = new SpeechSynthesisUtterance(text);
        u.voice = voice;
        u.lang = "ko-KR";
        u.rate = 1.05;
        u.onend = u.onerror = fin;
        synth.speak(u);
        timer = setTimeout(fin, 3000 + text.length * 220);
      } else timer = setTimeout(fin, 900 + text.length * 70);
    };
    next();
  }

  /* ---------- 마이크 (크롬 음성 인식) ---------- */
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  function startMic() {
    const rec = new SR();
    rec.lang = "ko-KR";
    rec.continuous = true;
    rec.interimResults = true;
    let alive = true;
    setMode("mic", () => {
      alive = false;
      rec.stop();
      msg("듣기를 멈춤.");
    });
    msg("듣는 중. 중계 소리가 마이크에 들리게 해 주세요. (크롬 음성 인식은 소리를 구글 서버로 보내 받아씀)");
    rec.onresult = (ev) => {
      for (let i = ev.resultIndex; i < ev.results.length; i++) hear(ev.results[i][0].transcript, { interim: !ev.results[i].isFinal });
    };
    rec.onerror = (e) => {
      if (e.error === "not-allowed" || e.error === "service-not-allowed") {
        msg("마이크 사용이 막혀 있음. 주소창의 마이크 표시를 눌러 허용해 주세요.");
        alive = false;
        setMode(null);
      } else if (e.error === "network") msg("음성 인식에 인터넷이 필요함.");
    };
    rec.onend = () => alive && rec.start();
    rec.start();
  }

  /* ---------- 중계 탭 (서버의 Whisper, 점수판은 보지 않음) ---------- */
  async function startTab(stream = null) {
    const v = $("#tab");
    v.hidden = false;
    $("#ph").hidden = true;
    let s;
    try {
      s = await LiveInput.start({
        roi: "none", video: v, stream,
        onMessage: (m) => {
          if (m.type === "stt") hear(m.text);
          else if (m.type === "error") msg(`오류: ${m.message}`);
        },
        onEnd: () => {
          v.hidden = true;
          $("#ph").hidden = false;
          if (mode === "tab") setMode(null);
        },
      });
    } catch (e) {
      v.hidden = true;
      $("#ph").hidden = false;
      msg(e.name === "NotAllowedError" ? "화면 공유를 취소함." : `${e.message} (서버가 켜져 있어야 함)`);
      return;
    }
    setMode("tab", () => s.stop());
    msg(s.hasAudio ? "중계 탭의 해설을 듣는 중. 문자 해설은 보통 몇 초 뒤에 나옴." : "소리가 공유되지 않음. 다시 누르고 '탭 오디오 공유'를 켜 주세요.");
  }

  /* ---------- 시작 ---------- */
  $("#demoBtn").onclick = () => (mode === "demo" ? setMode(null) : startDemo());
  $("#micBtn").onclick = () => (mode === "mic" ? setMode(null) : startMic());
  $("#tabBtn").onclick = () => (mode === "tab" ? setMode(null) : startTab());
  if (!SR) {
    $("#micBtn").disabled = true;
    $("#micBtn").title = "크롬이나 엣지에서 사용 가능";
  }
  const noTab = () => {
    $("#tabBtn").disabled = true;
    $("#tabBtn").title = "서버와 함께 열었을 때 사용 가능";
  };
  if (!location.protocol.startsWith("http")) noTab();
  else fetch("/api/health").then((r) => r.ok || Promise.reject()).catch(noTab);
  if (window.speechSynthesis) speechSynthesis.getVoices();

  window.__terms = { hear, SCRIPT, log };
})();
