/**
 * UI 컨트롤러
 *
 * 피드(feed)는 두 종류:
 *  - demo : mockFeed.js의 가상 경기 (오프라인에서도 동작)
 *  - live : 업로드한 영상을 백엔드가 분석해 WebSocket으로 보내주는 실제 인식 결과
 *
 * 재생 시각이 (step.t + lag)를 지나면 그 스텝을 처리합니다.
 * live 모드는 해설 음성이 스코어보드 변화보다 늦게 나오는 경우가 많아 lag만큼 기다렸다가 판단합니다.
 */
(() => {
  const $ = (s) => document.querySelector(s);
  const CAPTION_MS = 6500;
  const LIVE_LAG = FeedLogic.LAG;

  const demoFeed = () => ({
    kind: "demo",
    steps: MockFeed.steps,
    duration: MockFeed.duration,
    lag: 0,
    sttFor: (step) => step.stt,
  });

  const app = {
    level: "beginner",
    playing: false,
    speed: 1,
    t: 0,
    idx: 0,
    state: null,
    logs: [],
    feed: demoFeed(),
    videoMode: false,
    ws: null,
    gen: 0, // 되감기·영상 교체 시 늦게 도착한 비동기 결과를 버리기 위한 세대 번호
    chain: Promise.resolve(),
    lastTick: 0,
    capTimer: null,
    shownCaption: null,
  };

  const el = {
    stage: $("#stage"), video: $("#video"), scorebug: $("#scorebug"),
    hint: $("#hint"), hintText: $("#hintText"),
    caption: $("#caption"), capTitle: $("#capTitle"), capText: $("#capText"), capMeta: $("#capMeta"),
    play: $("#playBtn"), reset: $("#resetBtn"), seek: $("#seek"), speed: $("#speed"), time: $("#timeLabel"),
    ocr: $("#ocrOut"), stt: $("#sttOut"), vlm: $("#vlmOut"), llm: $("#llmOut"),
    logList: $("#logList"), logEmpty: $("#logEmpty"), cardView: $("#cardView"),
    chatList: $("#chatList"), chatForm: $("#chatForm"), chatInput: $("#chatInput"),
    backend: $("#backendStatus"), roi: $("#roiSelect"), progress: $("#progress"),
  };

  const fmt = (t) => `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  /* ---------------- 렌더링 ---------------- */

  function renderScorebug(s) {
    const pips = (n, max, cls) => Array.from({ length: max }, (_, i) => `<span class="pip ${cls} ${i < n ? "on" : ""}"></span>`).join("");
    const batting = s.half === "top" ? "away" : "home";
    el.scorebug.innerHTML = `
      <div class="sb-teams">
        <div class="sb-team ${batting === "away" ? "batting" : ""}"><span>${esc(s.teams.away)}</span><span class="sb-score">${s.score.away}</span></div>
        <div class="sb-team ${batting === "home" ? "batting" : ""}"><span>${esc(s.teams.home)}</span><span class="sb-score">${s.score.home}</span></div>
      </div>
      <div class="sb-inning"><span>${s.half === "top" ? "▲" : "▼"}</span><span>${s.inning}</span></div>
      <div class="sb-count">
        <div class="sb-row"><b>B</b>${pips(s.balls, 3, "b")}</div>
        <div class="sb-row"><b>S</b>${pips(s.strikes, 2, "s")}</div>
        <div class="sb-row"><b>O</b>${pips(Math.min(s.outs, 2), 2, "o")}</div>
      </div>
      <div class="sb-diamond"><div class="mini-diamond">
        <i class="d2 ${s.bases[1] ? "on" : ""}"></i><i class="d3 ${s.bases[2] ? "on" : ""}"></i><i class="d1 ${s.bases[0] ? "on" : ""}"></i>
      </div></div>`;
    s.bases.forEach((on, i) => $(`#runner${i + 1}`).classList.toggle("on", on));
  }

  const setNode = (id, active) => $(id).classList.toggle("active", active);

  function renderHint(s) {
    const id = Engine.predict(s);
    const hint = id && RULES[id].hint;
    el.hint.hidden = !hint;
    if (hint && el.hintText.textContent !== hint) {
      el.hintText.textContent = hint;
      el.hint.style.animation = "none";
      void el.hint.offsetWidth;
      el.hint.style.animation = "";
    }
  }

  /** 템플릿 자막 위에 LLM 자막이 있으면 덮어씀 */
  function captionFor(entry) {
    const cap = Captioner.generate(entry.event, entry.state, entry.prev, app.level);
    const ai = entry.llm && entry.llm[app.level];
    // 검증에서 떨어진 AI 자막은 쓰지 않고 템플릿 유지
    // compose 모드는 detail이 없음 → 룰카드 설명 그대로
    if (ai && ai.verified !== false) return { ...cap, text: ai.subtitle, detail: ai.detail || cap.detail, ai: true, mode: ai.mode };
    return { ...cap, rejected: ai && ai.verified === false ? ai : null };
  }

  function sourcesChips(entry, cap) {
    const chips = [];
    if (entry.event.ocr.length) chips.push(`<span class="chip ocr">스코어보드</span>`);
    if (entry.event.stt.length) chips.push(`<span class="chip stt">해설</span>`);
    if (entry.vlm.called && entry.vlm.confirmed) chips.push(`<span class="chip vlm">VLM 확인</span>`);
    if (cap.ai) chips.push(`<span class="chip ai">${cap.mode === "compose" ? "AI 상황 + 룰카드" : "AI 자막 · 검증 통과"}</span>`);
    else if (cap.rejected) chips.push(`<span class="chip vlm" title="${esc(cap.rejected.verify ? cap.rejected.verify.reason : "")}">AI 검증 탈락 → 기본 자막</span>`);
    else if (entry.llmPending) chips.push(`<span class="chip">AI 작성·검증 중…</span>`);
    return chips.join("");
  }

  function paintCaption(entry) {
    const cap = captionFor(entry);
    el.capTitle.textContent = cap.title;
    el.capText.textContent = cap.text;
    el.capMeta.textContent = `근거 신뢰도 ${(entry.event.conf * 100).toFixed(0)}%${cap.ai ? " · AI 자막" : ""} · 눌러서 자세히 보기`;
  }

  function showCaption(entry) {
    app.shownCaption = entry;
    paintCaption(entry);
    el.caption.hidden = false;
    el.caption.style.animation = "none";
    void el.caption.offsetWidth;
    el.caption.style.animation = "";
    clearTimeout(app.capTimer);
    app.capTimer = setTimeout(() => (el.caption.hidden = true), CAPTION_MS / app.speed);
  }

  function renderLog() {
    el.logEmpty.hidden = app.logs.length > 0;
    el.logList.innerHTML = app.logs
      .map((e, i) => {
        const cap = captionFor(e);
        return `<li data-i="${i}">
          <div class="log-head"><span class="log-title">${esc(cap.title)}</span><span class="log-time">${fmt(e.t)}</span></div>
          <div class="log-text">${esc(cap.text)}</div>
          <div class="chips">${sourcesChips(e, cap)}${cap.related.map((r) => `<span class="chip">+ ${esc(r.name)}</span>`).join("")}</div>
        </li>`;
      })
      .reverse()
      .join("");
  }

  function openCard(ruleId, entry) {
    const r = RULES[ruleId];
    const L = r[app.level];
    const s = entry ? entry.state : app.state || MockFeed.steps[0].state;
    const cap = entry ? captionFor(entry) : { text: typeof L.caption === "function" ? L.caption(s, null) : L.caption, detail: L.detail };
    let html = `
      <h2>${esc(r.name)}</h2>
      <div class="ref">📘 ${esc(r.ref)}</div>
      <section><h3>자막${cap.ai ? (cap.mode === "compose" ? " (AI 상황 한마디 + 검증된 룰카드 문장)" : " (AI 생성 · 검증 통과)") : ""}</h3>${esc(cap.text)}</section>
      ${cap.rejected ? `<section><h3>검증에서 걸러진 AI 자막</h3><s>${esc(cap.rejected.subtitle)}</s><div style="margin-top:4px;color:var(--muted)">이유: ${esc(cap.rejected.verify ? cap.rejected.verify.reason : "")}</div></section>` : ""}
      ${entry && Explain.why(entry.event.type, entry.state, entry.prev) ? `<section><h3>이 장면에서는</h3>${esc(Explain.why(entry.event.type, entry.state, entry.prev)).replace(/\n/g, "<br>")}</section>` : ""}
      <section><h3>자세한 설명 (${app.level === "beginner" ? "입문" : "중급"})</h3>${esc(cap.detail || L.detail)}</section>`;
    if (r.hint) html += `<section><h3>예고 조건</h3>${esc(r.hint)}</section>`;
    if (entry) {
      const ev = entry.event;
      html += `
        <section><h3>감지 근거 · ${fmt(entry.t)}</h3>
          ${ev.ocr.length ? `<div>🟩 스코어보드: ${esc(ev.ocr.join(", "))}</div>` : ""}
          ${ev.stt.length ? `<div>🟦 해설 키워드: ${esc(ev.stt.join(", "))}</div>` : ""}
          ${entry.vlm.called ? `<div>🟥 VLM: ${esc(entry.vlm.desc)} ${entry.vlm.confirmed ? "(확인)" : "(미확인)"}</div>` : `<div>⬜ VLM: 호출 안 함 (신뢰도 충분)</div>`}
          ${entry.stt ? `<div style="margin-top:4px;color:var(--muted)">해설: “${esc(entry.stt)}”</div>` : ""}
          <div style="margin-top:4px;color:var(--muted)">최종 신뢰도 ${(ev.conf * 100).toFixed(0)}%</div>
          ${ev.related.length ? `<div style="margin-top:6px">관련 규칙: ${ev.related.map((id) => `<button class="related-btn" data-rule="${id}">${esc(RULES[id].name)}</button>`).join("")}</div>` : ""}
        </section>
        <section><h3>LLM 입력 구성 (백엔드가 규칙서 발췌를 덧붙여 전송)</h3><pre>${esc(Captioner.buildPrompt(ev, entry.state, entry.prev, app.level, entry.stt))}</pre></section>`;
    }
    el.cardView.innerHTML = html;
    el.cardView.querySelectorAll(".related-btn").forEach((b) => (b.onclick = () => openCard(b.dataset.rule)));
    switchTab("card");
  }

  function switchTab(name) {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("on", t.dataset.tab === name));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("on", p.id === `panel-${name}`));
  }

  /* ---------------- 파이프라인 ---------------- */

  /** 1) 상태 반영 — 즉시 실행 */
  function applyState(step, prev) {
    const cur = step.state;
    app.state = cur;
    const diffs = [];
    if (prev) {
      if (prev.balls !== cur.balls || prev.strikes !== cur.strikes) diffs.push(`카운트 ${prev.balls}-${prev.strikes}→${cur.balls}-${cur.strikes}`);
      if (prev.outs !== cur.outs) diffs.push(`아웃 ${prev.outs}→${cur.outs}`);
      if (prev.bases.join() !== cur.bases.join()) diffs.push(`${basesText(prev)}→${basesText(cur)}`);
      if (prev.score.home !== cur.score.home || prev.score.away !== cur.score.away) diffs.push("득점!");
      if (prev.half !== cur.half || prev.inning !== cur.inning) diffs.push("공수교대");
    }
    el.ocr.innerHTML = `${Captioner.halfText(cur)} ${cur.outs}아웃 ${cur.balls}B ${cur.strikes}S<br><span class="sub">${esc(basesText(cur))}</span>${diffs.length ? `<br><span class="diff">Δ ${esc(diffs.join(" · "))}</span>` : ""}`;
    setNode("#nodeOcr", true);
    renderScorebug(cur);
    renderHint(cur);
  }

  /** 2) 이벤트 감지 → 자막 — 순서대로(체인) 실행, VLM은 비동기 */
  async function detectAndCaption(step, prev, stt, silent, gen) {
    const cur = step.state;
    const feed = app.feed;
    let result;
    // 직전 자막 이벤트 — 리플레이 뒤 늦게 반영된 같은 플레이를 또 감지하지 않게 (평가 페이지와 같은 규칙)
    const lastLog = app.logs.filter((e) => !e.secondary).pop(); // 두 번째 자막(공수교대 등)·기본 플레이는 제외 — 평가와 같은 기준
    const opts = { last: lastLog ? { type: lastLog.event.type, state: lastLog.state } : null, noStrikeout: !!step.noStrikeout };
    if (feed.kind === "live" && !silent) {
      setNode("#nodeVlm", false);
      // VLM·LLM 해설 분류기는 평가 결과 기본 꺼짐 (백엔드 RULECASTER_VLM=1 / RULECASTER_CLASSIFIER=1로 켬)
      const h = Api.health || {};
      const vlmFn = h.use_vlm
        ? async (cands) => {
            setNode("#nodeVlm", true);
            el.vlm.innerHTML = `<span class="sub">키프레임 분석 중… (${esc(cands.map((c) => RULES[c.type].name).join(", "))})</span>`;
            // 리플레이 공백 뒤 스텝이면 실제 플레이는 공백 직전(since)에 있었으므로 그 시점 프레임을 봄
            const playT = step.since != null && step.t - step.since > 3 ? step.since + 0.5 : step.t;
            return Api.vlm(feed.videoId, playT, cands.map((c) => ({ id: c.type, name: RULES[c.type].name })), stt);
          }
        : null;
      const classifyFn = h.use_classifier && Api.llmUsable ? (text) => Api.classify(text) : null;
      result = await Engine.detectAsync(prev, cur, stt, vlmFn, classifyFn, opts);
    } else {
      // 데모: mockFeed의 가짜 VLM 응답 사용 / 되감기 재생: VLM 생략
      result = Engine.detect(prev, cur, stt, step.frame || null, feed.kind === "demo", opts);
    }
    if (gen !== app.gen) return;

    setNode("#nodeVlm", result.vlm.called);
    el.vlm.innerHTML = result.vlm.called
      ? `${result.vlm.confirmed ? "확인됨" : "미확인"}<br><span class="sub">${esc(result.vlm.desc)}</span>`
      : `<span class="sub">호출 안 함${result.candidates.length ? " (OCR+STT로 충분)" : ""}</span>`;

    // 18종 규칙이 아니면 안타·아웃·홈런 같은 기본 플레이 설명 (입문 수준만)
    const basic = !result.event && app.level === "beginner" && !step.sttOnly && !step.noStrikeout ? Plays.basic(prev, cur, stt) : null;
    if (basic) {
      const entry = { t: step.t, event: basic, vlm: { called: false }, state: cur, prev, stt, secondary: true };
      app.logs.push(entry);
      setNode("#nodeLlm", true);
      el.llm.innerHTML = `${esc(RULES[basic.type].name)}<br><span class="sub">기본 플레이 · ${(basic.conf * 100).toFixed(0)}%</span>`;
      if (!silent) showCaption(entry);
      renderLog();
      return;
    }
    if (!result.event) {
      setNode("#nodeLlm", false);
      el.llm.innerHTML = `<span class="sub">${result.candidates.length ? `후보 ${esc(RULES[result.candidates[0].type].name)} ${(result.candidates[0].conf * 100).toFixed(0)}% → 표시 안 함` : "감지된 규칙 이벤트 없음"}</span>`;
      return;
    }

    const entry = { t: step.t, event: result.event, vlm: result.vlm, state: cur, prev, stt };
    app.logs.push(entry);
    const cap = captionFor(entry);
    setNode("#nodeLlm", true);
    el.llm.innerHTML = `${esc(cap.title)}<br><span class="sub">${esc(cap.ref)} · ${(result.event.conf * 100).toFixed(0)}% · 템플릿</span>`;
    if (!silent) {
      showCaption(entry);
      if (Api.llmUsable && (Api.health || {}).caption_ai) upgradeWithLlm(entry, gen); // (기본 꺼짐: 실제 중계에서 AI 한마디가 사실과 다르거나 부적절했음) 템플릿 먼저 → AI 자막으로 교체 (2단계 응답)
    }
    // 같은 스텝의 두 번째 자막 (예: 이닝 끝 삼진 → 공수교대): 첫 자막을 절반쯤 보여준 뒤 이어서 표시
    for (const type of result.event.also || []) {
      const c = result.candidates.find((x) => x.type === type);
      const extra = { t: step.t, event: { ...c, related: [], also: [] }, vlm: { called: false }, state: cur, prev, stt, secondary: true };
      app.logs.push(extra);
      if (!silent) setTimeout(() => gen === app.gen && showCaption(extra), CAPTION_MS / 2 / app.speed);
    }
    renderLog();
  }

  /** 스코어보드 변화를 사실 문장으로 (작은 모델이 주자 이동을 지어내지 않게 미리 계산해서 전달) */
  function describeChange(p, c) {
    const parts = [];
    if (p.balls !== c.balls || p.strikes !== c.strikes) parts.push(`카운트 ${p.balls}볼 ${p.strikes}스트라이크 → ${c.balls}볼 ${c.strikes}스트라이크`);
    if (c.outs !== p.outs) parts.push(`아웃 ${p.outs} → ${c.outs}`);
    const runs = c.score.away + c.score.home - (p.score.away + p.score.home);
    if (runs > 0) {
      parts.push(`${runs}점 득점 (${c.teams.away} ${c.score.away} : ${c.score.home} ${c.teams.home})`);
      const lead = (s) => Math.sign(s.score.away - s.score.home);
      if (lead(c) === 0) parts.push("동점");
      else if (lead(p) !== 0 && lead(p) !== lead(c)) parts.push("역전");
    }
    if (c.bases.every(Boolean)) parts.push("만루");
    if (p.bases.join() !== c.bases.join()) {
      parts.push(`주자 ${basesText(p)} → ${basesText(c)}`);
      // 주자 수가 같고 한 자리만 바뀌었으면 누가 어디로 갔는지 명시
      const left = [0, 1, 2].filter((i) => p.bases[i] && !c.bases[i]);
      const arrived = [0, 1, 2].filter((i) => !p.bases[i] && c.bases[i]);
      if (left.length === 1 && arrived.length === 1 && arrived[0] > left[0]) parts.push(`${left[0] + 1}루 주자가 ${arrived[0] + 1}루로 진루`);
    }
    if (p.half !== c.half || p.inning !== c.inning) parts.push("공수교대");
    return parts.join(", ") || "스코어보드 변화 없음";
  }

  async function upgradeWithLlm(entry, gen) {
    const level = app.level;
    const r = RULES[entry.event.type];
    entry.llmPending = true;
    const started = performance.now();
    try {
      const res = await Api.caption({
        level,
        event_id: entry.event.type,
        event_name: r.name,
        conf: entry.event.conf,
        state_text: Captioner.stateText(entry.state),
        prev_text: entry.prev ? Captioner.stateText(entry.prev) : "",
        stt: entry.stt || "",
        rule_ref: r.ref,
        rule_detail: `${r.beginner.detail} ${r.intermediate.detail}`,
        template: Captioner.generate(entry.event, entry.state, entry.prev, level).text,
        change_text: entry.prev ? describeChange(entry.prev, entry.state) : "",
        prev_bases: entry.prev ? entry.prev.bases : [],
        cur_bases: entry.state.bases,
      });
      Api.markLlmOk();
      if (gen !== app.gen) return;
      entry.llm = { ...(entry.llm || {}), [level]: res };
      const secs = ((performance.now() - started) / 1000).toFixed(1);
      const how = res.verified === false ? "AI 자막 탈락 → 기본 자막 유지" : res.mode === "compose" ? "AI 상황 한마디 + 룰카드" : "AI 자막 검증 통과";
      el.llm.innerHTML = `${esc(r.name)}<br><span class="sub">${how} · ${secs}초${res.sources && res.sources.length ? ` · 규칙서 ${res.sources.length}건` : ""}</span>`;
      if (app.shownCaption === entry && !el.caption.hidden) paintCaption(entry);
    } catch (e) {
      Api.markLlmError(e.message);
      renderBackendStatus();
    } finally {
      entry.llmPending = false;
      if (gen === app.gen) renderLog();
    }
  }

  function processStep(step, silent) {
    const prev = app.state;
    applyState(step, prev);
    const stt = step.stt != null ? step.stt : app.feed.sttFor(step, prev ? app.prevStepT : null);
    // 해설 전용 스텝은 자막이 나올 때만 그 문장을 소비 (평가 페이지와 같은 규칙, feed.js)
    if (!step.sttOnly || FeedLogic.consumes(prev, stt)) app.prevStepT = step.t;
    if (app.feed.kind === "demo") {
      el.stt.textContent = `“${stt}”`;
      setNode("#nodeStt", true);
    }
    if (!prev) return;
    const gen = app.gen;
    app.chain = app.chain.then(() => detectAndCaption(step, prev, stt, silent, gen)).catch((e) => console.error(e));
  }

  /** 점수판 스텝을 거치지 않고 바로 내는 자막 (끊긴 화면의 삼진, 탈삼진 그래픽) */
  function emitDirect(type, t, conf, state, stt, why, silent) {
    const gen = app.gen;
    app.chain = app.chain.then(() => {
      if (gen !== app.gen) return;
      const entry = { t, event: { type, conf, ocr: why, stt: stt ? [stt] : [], related: [], also: [] }, vlm: { called: false }, state, prev: state, stt, direct: true };
      app.logs.push(entry);
      if (!silent) showCaption(entry);
      renderLog();
    });
  }

  /** 다음 스텝이 '끊긴 화면 + 이닝 교체'면 끊기기 직전 삼진을 먼저 냄 (feed.js cutStrikeout) */
  function nextCut(t) {
    const { feed, idx } = app;
    const s = feed.steps[idx];
    if (feed.kind !== "live" || !s || s.cutDone || idx < 1) return null;
    const c = FeedLogic.cutStrikeout(feed.steps, idx, feed.segments);
    return c && c.t + feed.lag <= t ? { c, s } : null;
  }

  function resetFeed() {
    app.gen++;
    app.feed.kIdx = 0;
    app.feed.kDone = [];
    app.feed.steps.forEach((s) => ((s.cutDone = false), (s.noStrikeout = false)));
    app.chain = Promise.resolve();
    app.idx = 0;
    app.feed.segIdx = 0;
    app.state = null;
    app.prevStepT = null;
    app.logs = [];
    clearTimeout(app.capTimer);
    el.caption.hidden = true;
    ["#nodeOcr", "#nodeStt", "#nodeVlm", "#nodeLlm"].forEach((n) => setNode(n, false));
    [el.ocr, el.stt, el.vlm, el.llm].forEach((n) => (n.textContent = "대기"));
    renderLog();
  }

  /** 지정 시각까지 피드를 적용 (뒤로 감기 시 처음부터 조용히 재생) */
  function advanceTo(t, silent = false) {
    if (t < app.t - 0.05) {
      resetFeed();
      silent = true;
    }
    app.t = t;
    const feed = app.feed;
    const { steps, lag } = feed;
    // 스코어보드 스텝과 '해설만 있는 이벤트'를 시간 순서대로 섞어서 처리
    // 실시간: 그 장면의 해설까지 받아쓴 뒤 판단 (소리가 없거나 많이 밀리면 최대 7초만 기다림)
    const ready = (at) => !app.live || !app.live.hasAudio || feed.sttT >= at + lag || t - at > lag + 7;
    for (;;) {
      const cut = nextCut(t);
      if (cut) {
        cut.s.cutDone = cut.s.noStrikeout = true;
        emitDirect("strikeout", cut.c.t, cut.c.conf, cut.c.state, cut.c.stt, ["2스트라이크에서 화면 전환, 이닝 교체"], silent && t - (cut.c.t + lag) > 1.5);
        continue;
      }
      const kt = feed.kind === "live" ? feed.k[feed.kIdx] : null;
      if (kt != null && kt + lag <= t && !(app.idx < steps.length && steps[app.idx].t <= kt)) {
        feed.kIdx++;
        feed.kDone.push(kt);
        const at = app.state;
        app.chain = app.chain.then(() => {
          if (!at || app.logs.some((e) => e.event.type === "strikeout" && kt - e.t <= 6 && kt >= e.t)) return;
          emitDirect("strikeout", kt, 0.9, at, "", ["탈삼진 그래픽"], silent && t - (kt + lag) > 1.5);
        });
        continue;
      }
      const step = app.idx < steps.length && steps[app.idx].t + lag <= t && ready(steps[app.idx].t) ? steps[app.idx] : null;
      const seg = feed.kind === "live" ? nextSttOnlySeg(t) : null;
      if (!step && !seg) break;
      if (step && (!seg || step.t <= seg.start)) {
        app.idx++;
        const since = step.since ?? step.t;
        if (feed.kind === "live" && feed.kDone.some((k) => (since >= k - 4 && since <= k + 4) || Math.abs(step.t - k) <= 4)) step.noStrikeout = true;
        processStep(step, silent && t - (step.t + lag) > 1.5);
      } else {
        feed.segIdx++;
        if (seg.useful) processStep({ t: seg.start, state: app.state, stt: seg.text, sttOnly: true }, silent && t - (seg.start + lag) > 1.5);
      }
    }
    if (feed.kind === "live") renderLiveStt(t);
    el.seek.value = t;
    el.time.textContent = fmt(t);
  }

  /* ---------------- live 피드 (백엔드) ---------------- */

  function liveFeed(videoId) {
    const feed = {
      kind: "live",
      videoId,
      steps: [],
      segments: [],
      duration: 0,
      lag: LIVE_LAG,
      done: false,
      segIdx: 0,
      sttT: -1, // 해설을 받아쓴 시각 (실시간)
      k: [], // 탈삼진 그래픽 시각
      kIdx: 0,
      kDone: [],
      analyzedT: 0, // 영상 분석이 진행된 시각
      sttFor: (step, prevT) => FeedLogic.sttFor(feed.segments, step, prevT, LIVE_LAG),
    };
    return feed;
  }

  /**
   * 스코어보드가 바뀌지 않는 이벤트(2스트라이크 파울, 견제, 비디오 판독 등)는
   * 해설 문장에 규칙 키워드가 있고 근처에 상태 변화가 없을 때 '가상 스텝'으로 처리 (규칙은 feed.js)
   */
  function nextSttOnlySeg(t) {
    const feed = app.feed;
    const seg = feed.segments[feed.segIdx];
    if (!seg || !app.state || seg.start + feed.lag > t) return null;
    // 영상 분석이 이 구간을 지나가기 전에는 '상태 변화 없음'을 확신할 수 없으므로 대기
    if (!feed.done && seg.start + 3 > feed.analyzedT) return null;
    return { ...seg, useful: FeedLogic.isSttOnlyEvent(feed.steps, seg) };
  }

  function renderLiveStt(t) {
    const segs = app.feed.segments;
    let cur = null;
    for (const s of segs) if (s.start <= t) cur = s;
    if (cur && el.stt.dataset.seg !== String(cur.start)) {
      el.stt.dataset.seg = String(cur.start);
      el.stt.textContent = `“${cur.text}”`;
      setNode("#nodeStt", t - cur.end < 3);
    } else if (!segs.length) {
      el.stt.innerHTML = `<span class="sub">${app.feed.sttSource === "none" ? "음성 인식 꺼짐 (.srt를 함께 올리거나 faster-whisper 설치)" : "인식 대기"}</span>`;
    }
  }

  function onLiveMessage(feed, m) {
    if (feed !== app.feed) return;
    if (m.type === "step") {
      feed.steps.push({ t: m.t, since: m.since, state: m.state });
      feed.analyzedT = Math.max(feed.analyzedT, m.t);
    } else if (m.type === "stt_t") {
      feed.sttT = m.t;
    } else if (m.type === "searching") {
      el.progress.textContent = "점수판을 아직 못 찾았어요. 중계 영상이 화면에 꽉 차지 않으면 '영상 영역 맞추기'로 영상 부분을 드래그해 주세요.";
    } else if (m.type === "roi") {
      el.progress.textContent = `점수판 모양: ${m.name} (자동)`;
    } else if (m.type === "kgraphic") {
      feed.k.push(m.t);
    } else if (m.type === "stt") {
      feed.segments.push(m);
      feed.segments.sort((a, b) => a.start - b.start);
    }
    else if (m.type === "meta") {
      feed.duration = m.duration || feed.duration;
    } else if (m.type === "source") {
      if (m.stt) feed.sttSource = m.stt;
      if ("ocr" in m) feed.ocr = m.ocr;
    } else if (m.type === "progress") {
      feed.analyzedT = Math.max(feed.analyzedT, m.t);
      el.progress.textContent = `분석 ${fmt(m.t)}`;
    } else if (m.type === "done") {
      feed.done = true;
      el.progress.textContent = `분석 완료 · 상태 변화 ${feed.steps.length}건 · 해설 ${feed.segments.length}문장`;
    } else if (m.type === "error") {
      el.progress.textContent = `⚠ ${m.message}`;
    }
  }

  /** 내 PC에 있는 영상 바로 열기: index.html?video=videos/이름.mp4&roi=tving (시연용, 분석 결과 재사용) */
  const loadLocal = (path, roi) => loadVideo(null, null, { path, roi });

  /* ---------------- 실시간 중계 ---------------- */
  async function startLive(stream = null) {
    stopLive();
    setPlaying(false);
    if (app.ws) app.ws.close();
    el.progress.textContent = "중계가 나오는 탭을 고르고 '탭 오디오 공유'를 켜 주세요";
    el.video.removeAttribute("src");
    app.videoMode = true;
    el.stage.classList.add("has-video");
    const feed = liveFeed(null);
    app.feed = feed;
    resetFeed();
    app.t = 0;
    try {
      app.live = await LiveInput.start({
        roi: el.roi.value || "auto", video: el.video, stream,
        onMessage: (m) => onLiveMessage(feed, m),
        onEnd: () => {
          app.live = null;
          setPlaying(false);
          $("#liveBtn").textContent = "📺 실시간 중계 보기";
          $("#cropBtn").hidden = true;
          el.progress.textContent = "실시간 보기를 끝냈어요";
        },
      });
    } catch (e) {
      el.progress.textContent = e.name === "NotAllowedError" ? "화면 공유를 취소했어요" : `⚠ 실시간 시작 실패: ${e.message}`;
      return;
    }
    $("#liveBtn").textContent = "■ 실시간 끝내기";
    $("#cropBtn").hidden = false;
    el.progress.textContent = `점수판을 찾는 중…${app.live.hasAudio ? "" : " (소리가 공유되지 않아 해설 없이 점수판만 봐요)"}`;
    setPlaying(true);
  }
  function stopLive() {
    if (app.live) app.live.stop();
  }

  /** 공유 화면에서 영상 부분을 드래그로 지정 */
  function pickCrop() {
    const box = document.createElement("div"), sel = document.createElement("div");
    box.className = "crop-layer";
    sel.className = "crop-sel";
    box.append(sel);
    el.stage.append(box);
    let a = null;
    const at = (e) => {
      // 영상이 stage 안에서 비율 맞춰(contain) 그려지는 부분 기준 0~1
      const r = el.video.getBoundingClientRect(), k = Math.min(r.width / el.video.videoWidth, r.height / el.video.videoHeight);
      const w = el.video.videoWidth * k, h = el.video.videoHeight * k, x0 = r.left + (r.width - w) / 2, y0 = r.top + (r.height - h) / 2;
      return { x: Math.min(1, Math.max(0, (e.clientX - x0) / w)), y: Math.min(1, Math.max(0, (e.clientY - y0) / h)), px: e.clientX, py: e.clientY };
    };
    box.onpointerdown = (e) => ((a = at(e)), box.setPointerCapture(e.pointerId));
    box.onpointermove = (e) => {
      if (!a) return;
      const r = box.getBoundingClientRect();
      Object.assign(sel.style, { left: `${Math.min(a.px, e.clientX) - r.left}px`, top: `${Math.min(a.py, e.clientY) - r.top}px`, width: `${Math.abs(e.clientX - a.px)}px`, height: `${Math.abs(e.clientY - a.py)}px` });
    };
    box.onpointerup = (e) => {
      const b = at(e);
      box.remove();
      if (!app.live || !a || Math.abs(b.x - a.x) < 0.1 || Math.abs(b.y - a.y) < 0.1) return;
      app.live.crop = { x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(b.x - a.x), h: Math.abs(b.y - a.y) };
      el.progress.textContent = "영상 영역을 맞췄어요. 점수판을 다시 찾는 중…";
    };
  }

  async function loadVideo(videoFile, srtFile, local = null) {
    stopLive();
    setPlaying(false);
    if (app.ws) app.ws.close();
    el.video.src = local ? `/${local.path}` : URL.createObjectURL(videoFile);
    el.video.playbackRate = app.speed;
    app.videoMode = true;
    el.stage.classList.add("has-video");
    el.video.onloadedmetadata = () => (el.seek.max = el.video.duration);

    if (Api.online) {
      el.progress.textContent = "업로드 중…";
      try {
        const res = local ? await Api.openLocal(local.path, local.roi) : await Api.upload(videoFile, srtFile, el.roi.value);
        const feed = liveFeed(res.id);
        app.feed = feed;
        app.ws = Api.stream(res.id, (m) => onLiveMessage(feed, m));
        el.progress.textContent = `${res.roi === "auto" ? "점수판 모양 찾는 중…" : "분석 시작"} (${res.roi}${res.srt ? ", 자막 파일 사용" : ""})`;
      } catch (e) {
        el.progress.textContent = `⚠ 업로드 실패: ${e.message} — 데모 피드로 재생합니다`;
        app.feed = demoFeed();
      }
    } else {
      app.feed = demoFeed();
      el.progress.textContent = "백엔드 없음 — 영상 위에 데모 피드를 재생합니다";
    }
    resetFeed();
    app.t = 0;
    advanceTo(0);
  }

  /* ---------------- 재생 루프 ---------------- */

  function tick(now) {
    if (!app.playing) return;
    if (app.live) {
      advanceTo(app.live.now());
    } else if (app.videoMode) {
      advanceTo(el.video.currentTime);
      if (el.video.ended) return setPlaying(false);
    } else {
      const dt = (now - app.lastTick) / 1000;
      const t = Math.min(app.t + dt * app.speed, app.feed.duration);
      advanceTo(t);
      if (t >= app.feed.duration) return setPlaying(false);
    }
    app.lastTick = now;
    requestAnimationFrame(tick);
  }

  function setPlaying(on) {
    app.playing = on;
    el.play.textContent = on ? "❚❚ 일시정지" : "▶ 재생";
    if (app.videoMode && (el.video.src || el.video.srcObject)) on ? el.video.play() : el.video.pause();
    if (on) {
      if (!app.videoMode && app.t >= app.feed.duration) {
        resetFeed();
        app.t = 0;
      }
      app.lastTick = performance.now();
      requestAnimationFrame(tick);
    }
  }

  /* ---------------- 질문하기 ---------------- */

  /** 질문에 맞는 카드 찾기: 룰카드 + 기초 용어. 긴 낱말이 맞을수록 높은 점수 */
  const ALL_CARDS = () => ({ ...RULES, ...GLOSSARY });
  function rankCards(q) {
    const flat = q.replace(/\s/g, "");
    return Object.entries(ALL_CARDS())
      .map(([id, r]) => {
        const terms = [r.name.split(" ")[0].split("(")[0], ...(r.keywords || []), ...(r.ask || [])];
        return { id, r, score: terms.reduce((m, k) => (k && flat.includes(k.replace(/\s/g, "")) ? Math.max(m, k.length) : m), 0) };
      })
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score);
  }

  /** 카드 문장 그대로 답함 (AI가 규칙을 새로 쓰지 않음). 방금 나온 장면이면 그 장면의 이유도 붙임 */
  function cardAnswer(id, sceneFirst = false) {
    const r = ALL_CARDS()[id];
    const entry = [...app.logs].reverse().find((e) => e.event.type === id);
    const why = entry ? Explain.why(id, entry.state, entry.prev) : "";
    const detail = r.detail || (r[app.level] || r.beginner).detail;
    const scene = why ? `▶ ${fmt(entry.t)} 장면 (${r.name})\n${why}` : "", card = `📘 ${r.name} (${r.ref})\n${detail}`;
    return (sceneFirst ? [scene, card] : [card, scene]).filter(Boolean).join("\n\n");
  }

  async function answer(q) {
    // "방금 왜 아웃이야?" → 마지막 자막의 장면이 먼저 (아웃을 물으면 마지막 '아웃' 장면)
    const recent = /방금|아까|이번|지금/.test(q);
    const askOut = /아웃/.test(q);
    const last = [...app.logs].reverse().find((e) => !askOut || !recent || /out|strikeout|double_play|infield_fly|sac_|force/.test(e.event.type)) || app.logs[app.logs.length - 1];
    let ids = recent && last && !/뭐예요|뭐야|무슨 뜻|이란/.test(q) ? [last.event.type] : rankCards(q).slice(0, 1).map((x) => x.id);
    if (!ids.length && last && /방금|지금|이거|이건|저거|왜\s*(그래|그런|이래|저래|이런)|무슨\s*(일|상황)|뭐야|뭔가요/.test(q)) ids = [last.event.type];
    // 그래도 없으면 AI가 카드 하나를 고름 (고르기만 하고 설명은 카드 문장)
    if (!ids.length && Api.llmUsable) {
      try {
        ids = await Api.route(q, Object.entries(ALL_CARDS()).map(([id, r]) => ({ id, name: `${r.name} — ${(r.detail || r.beginner.detail).split(/[.요]\s/)[0].slice(0, 60)}` })));
      } catch (e) {
        Api.markLlmError(e.message);
        renderBackendStatus();
      }
    }
    ids = ids.filter((id) => ALL_CARDS()[id]).slice(0, 1);
    if (!ids.length) return "그 질문에 맞는 규칙 카드를 찾지 못했어요. 규칙 이름(예: 인필드플라이, 볼넷)이나 '방금 왜 아웃이야?'처럼 물어봐 주세요.";
    return cardAnswer(ids[0], recent);
  }

  function addMsg(text, who) {
    const d = document.createElement("div");
    d.className = `msg ${who}`;
    d.textContent = text;
    el.chatList.appendChild(d);
    el.chatList.scrollTop = el.chatList.scrollHeight;
    return d;
  }

  /* ---------------- 백엔드 상태 ---------------- */

  function renderBackendStatus() {
    const h = Api.health;
    if (!h) {
      el.backend.className = "backend off";
      el.backend.textContent = "오프라인 데모";
      el.backend.title = "backend/ 에서 uvicorn을 실행하고 http://localhost:8000 으로 접속하면 실제 분석이 켜집니다";
      el.roi.hidden = true;
      return;
    }
    const llmOk = h.llm.state !== "error";
    el.backend.className = `backend ${llmOk ? "on" : "warn"}`;
    const llmMark = h.llm.state === "ok" ? "✓" : h.llm.state === "error" ? "✗" : "?";
    const where = h.llm.provider === "ollama" ? "로컬" : "Claude";
    el.backend.textContent = `백엔드 · ${where} ${llmMark} · OCR ${h.ocr ? "✓" : "–"} · STT ${h.stt === "whisper" ? "✓" : "srt"}`;
    el.backend.title = llmOk ? `모델: ${h.llm.model}` : `LLM 오류: ${h.llm.error}`;
    el.roi.hidden = false;
    const cur = el.roi.value;
    el.roi.innerHTML = `<option value="auto">점수판 모양: 자동</option>` + h.roi.map((n) => `<option value="${esc(n)}">점수판: ${esc(n)}</option>`).join("");
    if (h.roi.includes(cur)) el.roi.value = cur;
  }

  /* ---------------- 이벤트 바인딩 ---------------- */

  el.play.onclick = () => setPlaying(!app.playing);
  el.reset.onclick = () => {
    setPlaying(false);
    if (app.videoMode) el.video.currentTime = 0;
    resetFeed();
    app.t = 0;
    advanceTo(0);
  };
  el.seek.oninput = () => {
    const t = parseFloat(el.seek.value);
    if (app.videoMode) el.video.currentTime = t;
    advanceTo(t, true);
  };
  // 탭이 백그라운드여도 영상은 계속 재생되므로 timeupdate로도 진행 (rAF는 백그라운드에서 멈춤)
  el.video.ontimeupdate = () => {
    if (app.videoMode && !app.live && !el.video.seeking && el.video.currentTime > app.t) advanceTo(el.video.currentTime);
  };
  el.video.onended = () => app.playing && setPlaying(false);
  el.speed.onchange = () => {
    app.speed = parseFloat(el.speed.value);
    el.video.playbackRate = app.speed;
  };

  document.querySelectorAll("#levelSeg button").forEach((b) => {
    b.onclick = () => {
      app.level = b.dataset.level;
      document.querySelectorAll("#levelSeg button").forEach((x) => x.classList.toggle("on", x === b));
      renderLog();
      if (!el.caption.hidden && app.shownCaption) paintCaption(app.shownCaption);
    };
  });

  document.querySelectorAll(".tab").forEach((t) => (t.onclick = () => switchTab(t.dataset.tab)));

  el.caption.onclick = () => app.shownCaption && openCard(app.shownCaption.event.type, app.shownCaption);
  el.logList.onclick = (e) => {
    const li = e.target.closest("li");
    if (li) {
      const entry = app.logs[+li.dataset.i];
      openCard(entry.event.type, entry);
    }
  };

  el.chatForm.onsubmit = async (e) => {
    e.preventDefault();
    const q = el.chatInput.value.trim();
    if (!q) return;
    addMsg(q, "user");
    el.chatInput.value = "";
    const pending = addMsg("…", "bot");
    pending.textContent = await answer(q);
    el.chatList.scrollTop = el.chatList.scrollHeight;
  };

  $("#videoInput").onchange = (e) => {
    const files = [...e.target.files];
    const video = files.find((f) => f.type.startsWith("video/") || /\.(mp4|webm|mov|mkv|avi)$/i.test(f.name));
    const srt = files.find((f) => /\.srt$/i.test(f.name));
    if (!video) {
      el.progress.textContent = "⚠ 영상 파일을 함께 선택해 주세요 (.srt는 선택)";
      return;
    }
    loadVideo(video, srt);
    e.target.value = "";
  };

  $("#liveBtn").onclick = () => (app.live ? stopLive() : startLive());
  $("#cropBtn").onclick = pickCrop;

  /* ---------------- 시작 ---------------- */
  el.seek.max = app.feed.duration;
  advanceTo(0);
  Api.init().then(() => {
    renderBackendStatus();
    const q = new URLSearchParams(location.search);
    // 시험용: ?simlive=videos/이름.mp4 → 녹화 영상을 재생하며 화면 공유처럼 실시간으로 보냄
    if (q.get("simlive")) {
      const v = document.createElement("video");
      v.src = `/${q.get("simlive")}`;
      v.muted = q.get("sound") !== "1";
      v.currentTime = +(q.get("from") || 0);
      v.play().then(() => startLive(v.captureStream()));
      window.__sim = v;
    }
    if (q.get("video")) loadLocal(q.get("video"), q.get("roi") || "auto");
  });
  // 30초마다 백엔드 상태 갱신 (LLM이 일시적으로 꺼졌다가 복구되면 다시 사용)
  setInterval(() => Api.refreshHealth().then(renderBackendStatus), 30000);
})();
