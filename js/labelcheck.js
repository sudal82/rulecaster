/**
 * 정답 점검표 (label_check.html)
 * 사람이 AI 답을 보기 전에 먼저 고르고(blind), AI 답을 본 뒤 최종 판정(final)을 남깁니다.
 * 저장: eval_results/human_check/<별명>.json   자료: eval_results/label_check_items.json
 *
 * answers[id] = { blind: [규칙…] | null(모르겠음), final: [규칙…] | null, t: 고친 시각(선택) }
 * added = [{ test, t, type }]  점검 장면 밖에서 사람이 찾은 빠진 정답
 */
const LabelCheck = (() => {
  const $ = (id) => document.getElementById(id);
  const PRE = 13; // 기준 시각 몇 초 전부터 보여줄지
  const POST = 4;
  const NEAR = 6; // 같은 상황을 이웃 장면에서 또 고른 것으로 보는 간격(초)
  let data, rid, store, idx = 0, sel = new Set(), stopAt = null, saveTimer = null;

  const nameOf = (t) => (RULES[t] ? RULES[t].name : t);
  const names = (list) => (list === null ? "모르겠음" : list.length ? list.map(nameOf).join(", ") : "규칙 상황 없음");
  const same = (a, b) => a !== null && a.length === b.length && a.every((x) => b.includes(x));
  const mmss = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
  const testOf = (key) => data.tests.find((t) => t.key === key);
  const isDone = (it) => !!(store.answers[it.id] && "final" in store.answers[it.id]);

  /* ---------- 판정 → 사람 정답 ---------- */
  /** 시험 하나의 정답 목록을 판정대로 고침. 확인 안 한 장면과 '모르겠음'은 AI 정답을 그대로 둠 */
  function judged(key, d = data, st = store) {
    const items = d.items.filter((i) => i.test === key);
    const truth = []; // [시각, 규칙, 원래 시각]
    const extras = [];
    const added = [];
    for (const it of items) {
      const a = st.answers[it.id];
      const final = a && "final" in a ? a.final : null;
      const t = a && typeof a.t === "number" ? a.t : it.t;
      if (final === null) {
        it.labels.forEach((ty) => truth.push([it.t, ty, it.t]));
        continue;
      }
      it.labels.filter((ty) => final.includes(ty)).forEach((ty) => truth.push([t, ty, it.t]));
      final.filter((ty) => !it.labels.includes(ty)).forEach((ty) => extras.push([t, ty, it.t]));
    }
    for (const x of st.added) if (x.test === key) extras.push([x.t, x.type, x.t]);
    // 이웃 장면의 정답을 여기서 또 고른 것은 추가로 세지 않음 (고친 시각·원래 시각 중 하나라도 가까우면 같은 상황)
    for (const [t, ty, t0] of extras)
      if (!truth.some(([tt, y, tt0]) => y === ty && (Math.abs(tt - t) <= NEAR || Math.abs(tt0 - t0) <= NEAR))) {
        truth.push([t, ty, t0]);
        added.push({ test: key, t, type: ty });
      }
    return { truth: truth.map(([t, ty]) => [t, ty]).sort((a, b) => a[0] - b[0]), added };
  }
  const humanTruth = (key, d = data, st = store) => judged(key, d, st).truth;
  const aiTruth = (key, d = data) =>
    d.items.filter((i) => i.test === key).flatMap((i) => i.labels.map((ty) => [i.t, ty]));
  const scoreOf = (truth, ev) => Eval.score(truth, ev.map(([t, type]) => ({ t, type })));
  function pooled(keys, mode, truthFn) {
    const T = { tp: 0, fp: 0, fn: 0 };
    for (const k of keys) {
      const p = testOf(k).pred[mode];
      if (!p) return null;
      const s = scoreOf(truthFn(k), p.events);
      T.tp += s.tp; T.fp += s.fp; T.fn += s.fn;
    }
    const den = 2 * T.tp + T.fp + T.fn;
    return { ...T, f1: den ? (2 * T.tp) / den : 0 };
  }

  /** 일치 통계. 확인한 장면만 셈 */
  function stats(d = data, st = store) {
    const s = { done: 0, unsure: 0, blindSame: 0, blindN: 0, labels: 0, kept: 0, dropped: [], added: [], decoy: 0, decoyClean: 0, types: {} };
    for (const it of d.items) {
      const a = st.answers[it.id];
      if (!a || !("final" in a)) continue;
      s.done++;
      if (a.blind !== null) {
        s.blindN++;
        if (same(a.blind, it.labels)) s.blindSame++;
      }
      if (a.final === null) { s.unsure++; continue; }
      if (!it.labels.length) { s.decoy++; if (!a.final.length) s.decoyClean++; }
      for (const ty of it.labels) {
        const row = (s.types[ty] ||= { n: 0, kept: 0 });
        s.labels++; row.n++;
        if (a.final.includes(ty)) { s.kept++; row.kept++; } else s.dropped.push({ it, ty, final: a.final });
      }
    }
    for (const t of d.tests) s.added.push(...judged(t.key, d, st).added);
    return s;
  }

  /* ---------- 저장 ---------- */
  function save() {
    store.savedAt = Date.now();
    try { localStorage.setItem(`labelcheck:${rid}`, JSON.stringify(store)); } catch {}
    $("saved").textContent = "저장 중…";
    clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      try {
        const r = await fetch(`/api/labelcheck/${rid}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(store) });
        if (!r.ok) throw new Error(r.status);
        $("saved").textContent = "저장됨";
        $("saved").className = "backend on";
      } catch {
        $("saved").textContent = "서버 저장 실패 (이 브라우저에는 저장됨)";
        $("saved").className = "backend warn";
      }
    }, 300);
  }
  async function start() {
    rid = $("rid").value.trim();
    $("startErr").textContent = "";
    if (!/^[A-Za-z0-9_-]{1,20}$/.test(rid)) return void ($("startErr").textContent = "별명은 영문, 숫자, -, _ 만 쓸 수 있어요.");
    try {
      const get = async (u) => { const r = await fetch(u); if (!r.ok) throw new Error(r.status); return r.json(); };
      data = await get("/api/labelcheck-items");
      store = await get(`/api/labelcheck/${rid}`);
    } catch {
      return void ($("startErr").textContent = "서버에 연결하지 못했어요. 서버를 켠 뒤 다시 눌러 주세요.");
    }
    try {
      const local = JSON.parse(localStorage.getItem(`labelcheck:${rid}`) || "null");
      if (local && (local.savedAt || 0) > (store.savedAt || 0)) { store = local; save(); }
    } catch {}
    const first = data.items.findIndex((it) => !isDone(it));
    idx = first < 0 ? 0 : first;
    $("start").hidden = true;
    buildStatic();
    tab("check");
  }

  /* ---------- 점검 화면 ---------- */
  function buildStatic() {
    $("chips").innerHTML = Object.keys(RULES).filter((k) => !RULES[k].basic).map((k) => `<button class="pick" data-k="${k}" aria-pressed="false">${nameOf(k)}</button>`).join("") +
      `<button class="pick wide" data-k="none" aria-pressed="false">규칙 상황 없음 (안타·홈런·땅볼·뜬공 등)</button>` +
      `<button class="pick wide" data-k="unsure" aria-pressed="false">모르겠음</button>`;
    const HELP = { none: "위의 규칙 상황이 아닌 장면. 이닝이 끝나지 않은 평범한 아웃도 여기예요.", unsure: "화면이 끊기거나 판단이 어려울 때. 점수 계산에서는 AI 답을 그대로 둡니다." };
    $("chips").querySelectorAll(".pick").forEach((b) => {
      const k = b.dataset.k;
      const show = () => ($("help").textContent = HELP[k] || `${nameOf(k)}: ${RULES[k].beginner.detail}`);
      b.onmouseenter = show;
      b.onfocus = show;
      b.onclick = () => toggle(k);
    });
    $("addType").innerHTML = Object.keys(RULES).filter((k) => !RULES[k].basic).map((k) => `<option value="${k}">${nameOf(k)}</option>`).join("");
  }
  function toggle(k) {
    if (k === "none" || k === "unsure") sel = sel.has(k) ? new Set() : new Set([k]);
    else {
      sel.delete("none"); sel.delete("unsure");
      sel.has(k) ? sel.delete(k) : sel.add(k);
    }
    paint();
  }
  function paint() {
    $("chips").querySelectorAll(".pick").forEach((b) => b.setAttribute("aria-pressed", sel.has(b.dataset.k)));
    $("confirm").disabled = !sel.size;
  }
  const selList = () => (sel.has("unsure") ? null : [...sel].filter((k) => k !== "none"));

  function clip() {
    const it = data.items[idx];
    const v = $("v");
    const from = Math.max(0, it.t - PRE);
    stopAt = it.t + POST;
    v.currentTime = from;
    v.play().catch(() => {}); // 자동 재생이 막히면 사용자가 직접 재생
  }
  function show(i) {
    idx = i;
    const it = data.items[idx];
    const test = testOf(it.test);
    const v = $("v");
    const url = test.video;
    if (v.getAttribute("src") !== url) {
      v.setAttribute("src", url);
      v.onloadedmetadata = clip;
    } else clip();
    const inTest = data.items.filter((x) => x.test === it.test);
    $("where").textContent = `${test.name} · 장면 ${inTest.indexOf(it) + 1}/${inTest.length}`;
    $("clipInfo").textContent = `기준 시각 ${mmss(it.t)}`;
    const a = store.answers[it.id];
    sel = new Set();
    $("help").textContent = "상황 버튼에 마우스를 올리면 설명이 나와요.";
    if (a && "blind" in a) {
      sel = new Set(a.blind === null ? ["unsure"] : a.blind.length ? a.blind : ["none"]);
      paint(); lock(true); reveal();
    } else { paint(); lock(false); $("reveal").hidden = true; }
    progress();
    addList();
  }
  function lock(on) {
    $("chips").querySelectorAll(".pick").forEach((b) => (b.disabled = on));
    $("rowPick").hidden = on;
  }
  function progress() {
    const done = data.items.filter(isDone).length;
    $("count").textContent = `전체 ${done}/${data.items.length} 완료`;
    $("barFill").style.width = `${(100 * done) / data.items.length}%`;
    const key = data.items[idx].test;
    $("dots").innerHTML = data.items.map((it, i) => [it, i]).filter(([it]) => it.test === key)
      .map(([it, i], n) => `<button class="lcdot ${isDone(it) ? "done" : ""} ${i === idx ? "cur" : ""}" data-i="${i}" aria-label="장면 ${n + 1}">${n + 1}</button>`).join("") +
      data.tests.filter((t) => t.key !== key).map((t) => {
        const list = data.items.filter((x) => x.test === t.key);
        return `<button class="lcdot" data-i="${data.items.indexOf(list[0])}">${t.name.split(" ")[0]} ${list.filter(isDone).length}/${list.length}</button>`;
      }).join("");
    $("dots").querySelectorAll(".lcdot").forEach((b) => (b.onclick = () => show(+b.dataset.i)));
  }
  function confirmPick() {
    if (!sel.size) return;
    const it = data.items[idx];
    const blind = selList();
    const a = (store.answers[it.id] = { blind });
    if (same(blind, it.labels)) a.final = blind; // 같으면 바로 확정
    save(); lock(true); reveal(); progress();
  }
  function reveal() {
    const it = data.items[idx];
    const a = store.answers[it.id];
    const eq = same(a.blind, it.labels);
    const done = "final" in a;
    const chosen = (f) => (done && JSON.stringify(a.final) === JSON.stringify(f) ? " primary" : "");
    const r = $("reveal");
    r.hidden = false;
    r.innerHTML = `
      <p>내 답: <b>${names(a.blind)}</b><br>AI 답: <b>${names(it.labels)}</b> <span class="${eq ? "same" : "diff"}">${eq ? "같아요" : "달라요"}</span></p>
      <p class="muted">AI가 적어 둔 근거: <span id="why"></span></p>
      ${eq ? "" : `<p>다시 보고 최종 판정을 골라 주세요.</p><div class="row">
        ${a.blind === null ? "" : `<button class="btn${chosen(a.blind)}" id="fMine">내 답이 맞음</button>`}
        <button class="btn${chosen(it.labels)}" id="fAi">AI 답이 맞음</button>
        ${a.blind && a.blind.length && it.labels.length ? `<button class="btn${chosen([...new Set([...a.blind, ...it.labels])])}" id="fBoth">둘 다 맞음</button>` : ""}
        <button class="btn${chosen(null)}" id="fUnsure">모르겠음</button></div>`}
      <div class="row" style="margin-top:12px">
        <button class="btn primary" id="next" ${done ? "" : "disabled"}>다음 장면</button>
        <button class="btn" id="setT">기준 시각을 지금 재생 위치로 고치기</button>
        <button class="btn ghost" id="redo">다시 고르기</button>
      </div>
      <p class="muted" id="tNote"></p>`;
    $("why").textContent = it.why;
    $("tNote").textContent = typeof a.t === "number" ? `고친 시각 ${a.t.toFixed(1)}초 (원래 ${it.t}초)` : "";
    const fin = (f) => { a.final = f; save(); reveal(); progress(); };
    if ($("fMine")) $("fMine").onclick = () => fin(a.blind);
    if ($("fAi")) $("fAi").onclick = () => fin(it.labels.slice());
    if ($("fBoth")) $("fBoth").onclick = () => fin([...new Set([...a.blind, ...it.labels])]);
    if ($("fUnsure")) $("fUnsure").onclick = () => fin(null);
    $("setT").onclick = () => {
      const t = +$("v").currentTime.toFixed(1);
      if (Math.abs(t - it.t) > 30) return void ($("tNote").textContent = "기준 시각에서 30초 넘게 떨어져 있어요. 다른 장면이라면 아래 '빠진 상황'에 추가해 주세요.");
      a.t = t; save(); reveal();
    };
    $("redo").onclick = () => { // 첫 답(blind)은 AI 답을 본 뒤이므로 남겨 두고 최종 판정만 다시
      delete a.final; delete a.t; save(); reveal(); progress();
      if (same(a.blind, it.labels)) { a.final = a.blind; save(); reveal(); progress(); }
    };
    $("redo").hidden = eq && typeof a.t !== "number";
    $("redo").textContent = eq ? "시각 되돌리기" : "최종 판정 지우기";
    $("next").onclick = () => {
      const after = data.items.findIndex((x, i) => i > idx && !isDone(x));
      const any = after >= 0 ? after : data.items.findIndex((x) => !isDone(x));
      if (any < 0) tab("result"); else show(any);
    };
  }
  function addList() {
    const key = data.items[idx].test;
    const mine = store.added.map((x, i) => [x, i]).filter(([x]) => x.test === key);
    $("addList").innerHTML = mine.map(([x, i]) => `<div class="row" style="margin-top:8px"><span>${mmss(x.t)} ${nameOf(x.type)}</span><button class="btn ghost" data-i="${i}">삭제</button></div>`).join("");
    $("addList").querySelectorAll("button").forEach((b) => (b.onclick = () => { store.added.splice(+b.dataset.i, 1); save(); addList(); }));
  }

  /* ---------- 결과 ---------- */
  function renderResult() {
    const s = stats();
    const all = data.tests.map((t) => t.key);
    const fresh = ["test4", "test5", "test6", "test7", "test8"];
    const f = (x) => (x ? `${x.f1.toFixed(3)} (${x.tp}/${x.fp}/${x.fn})` : "-");
    const rows = [
      ["1~8차, 해설 포함", all, "F"], ["4~8차, 해설 포함", fresh, "F"], ["4~8차, 스코어보드만", fresh, "A"],
      ["6~8차, 해설 포함", fresh.slice(2), "F"], ["6~8차, 스코어보드만", fresh.slice(2), "A"],
    ].map(([n, ks, m]) => {
      const a = pooled(ks, m, (k) => aiTruth(k)), h = pooled(ks, m, (k) => humanTruth(k));
      return `<tr><td>${n}</td><td class="num">${f(a)}</td><td class="num">${f(h)}</td></tr>`;
    }).join("");
    const pct = (a, b) => (b ? `${a}/${b} (${Math.round((100 * a) / b)}%)` : "아직 없음");
    const complete = s.done === data.items.length;
    $("result").innerHTML = `
      <div class="card"><h2>점검 결과</h2>
        <p>${complete ? "모든 장면을 확인했어요." : `<b>아직 ${s.done}/${data.items.length} 장면만 확인했어요.</b> 확인하지 않은 장면은 AI 정답을 그대로 두고 계산합니다.`}</p>
        <div class="scroll"><table>
          <tr><td>AI 답을 보기 전에 고른 답이 같음</td><td class="num">${pct(s.blindSame, s.blindN)}</td></tr>
          <tr><td>최종 판정에서 맞다고 본 AI 정답</td><td class="num">${pct(s.kept, s.labels)}</td></tr>
          <tr><td>AI가 '규칙 상황 없음'으로 본 장면에 동의</td><td class="num">${pct(s.decoyClean, s.decoy)}</td></tr>
          <tr><td>사람이 추가한 정답</td><td class="num">${s.added.length}</td></tr>
          <tr><td>모르겠음</td><td class="num">${s.unsure}</td></tr>
        </table></div></div>
      <div class="card"><h2>F1 다시 계산</h2>
        <p class="muted">괄호는 맞음/잘못 뜸/놓침. 시험 당시 버전의 자막으로 계산해요. 1~3·6·8차 일부는 당시 기록에서 되살린 자막이라, 시각을 고친 장면은 최대 5초 차이가 날 수 있어요.</p>
        <div class="scroll"><table><tr><th></th><th class="num">AI 정답</th><th class="num">사람이 확인한 정답</th></tr>${rows}</table></div></div>
      <div class="card"><h2>상황별</h2><div class="scroll"><table><tr><th>상황</th><th class="num">맞다고 본 수</th></tr>
        ${Object.entries(s.types).sort((a, b) => b[1].n - a[1].n).map(([k, r]) => `<tr><td>${nameOf(k)}</td><td class="num">${r.kept}/${r.n}</td></tr>`).join("") || `<tr><td class="muted">아직 없음</td><td></td></tr>`}</table></div></div>
      <div class="card"><h2>바뀐 정답</h2><div class="scroll"><table><tr><th>시험</th><th>시각</th><th>AI 정답</th><th>사람 판정</th></tr>
        ${s.dropped.map((d) => `<tr><td>${testOf(d.it.test).name}</td><td>${mmss(d.it.t)}</td><td>${nameOf(d.ty)}</td><td>${names(d.final)}</td></tr>`).join("")}
        ${s.added.map((d) => `<tr><td>${testOf(d.test).name}</td><td>${mmss(d.t)}</td><td>없음</td><td>추가: ${nameOf(d.type)}</td></tr>`).join("")}
        ${s.dropped.length + s.added.length ? "" : `<tr><td colspan="4" class="muted">없음</td></tr>`}</table></div></div>`;
  }
  function tab(which) {
    if (!data) return;
    $("check").hidden = which !== "check";
    $("result").hidden = which !== "result";
    if (which === "check") show(idx);
    else { $("v").pause(); renderResult(); }
  }

  /* ---------- 연결 ---------- */
  $("go").onclick = start;
  $("rid").onkeydown = (e) => e.key === "Enter" && start();
  $("tabCheck").onclick = () => tab("check");
  $("tabResult").onclick = () => tab("result");
  $("replay").onclick = clip;
  $("back10").onclick = () => { stopAt = data.items[idx].t + POST; $("v").currentTime = Math.max(0, $("v").currentTime - 10); $("v").play().catch(() => {}); };
  $("fwd").onclick = () => { stopAt = Math.max($("v").currentTime, data.items[idx].t + POST) + 5; $("v").play().catch(() => {}); };
  $("confirm").onclick = confirmPick;
  $("addBtn").onclick = () => {
    store.added.push({ test: data.items[idx].test, t: +$("v").currentTime.toFixed(1), type: $("addType").value });
    save(); addList();
  };
  $("v").ontimeupdate = () => {
    if (!data) return;
    const t = $("v").currentTime;
    $("now").classList.toggle("on", Math.abs(t - data.items[idx].t) <= 1);
    if (stopAt !== null && t >= stopAt) { $("v").pause(); stopAt = null; } // 한 번만 멈춤 → 이어서 재생하면 계속 볼 수 있음
  };
  return { humanTruth, stats, scoreOf, pooled, get state() { return { data, store, idx }; } };
})();
