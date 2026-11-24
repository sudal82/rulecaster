/**
 * 평가 실험 (eval.html)
 *
 * 실험 1 — 이벤트 감지 + 소거 실험(ablation)
 *   A: 스코어보드만   K: + 해설 정확 키워드   F: + 발음 유사 키워드   B: F + LLM 해설 분류기   C: B + VLM
 *   정답과 같은 규칙이 ±TOL초 안에 감지되면 정답(TP). 자막 1개 = 대표 규칙 1개(관련 규칙은 채점 안 함).
 * 실험 2 — AI 자막 방식 비교: free(자유 생성) / judge(자유 생성 + 검증) / compose(상황 한마디 + 룰카드)
 *
 * 서비스 화면과 같은 코드(rules.js, engine.js, feed.js)를 그대로 사용합니다.
 */
const Eval = (() => {
  const TOL = 5; // 초
  const LAG = FeedLogic.LAG ?? 2.5; // (v3 비교 페이지의 옛 feed.js에는 LAG가 없음)

  const DATASETS = {
    synthetic: {
      name: "합성 영상 (가상 경기 7회말, 118초)",
      video: "tools/out/demo.webm",
      srt: "tools/out/demo.srt",
      roi: "demo",
      // tools/make_demo_video.py 의 각본 그대로 (대표 규칙)
      truth: [
        [12, "foul"], [16.5, "foul_two_strike"], [22, "pitch_clock"], [28, "dropped_third_strike"],
        [39, "hbp"], [52, "infield_fly"], [59, "balk"], [66, "abs"], [72, "sac_fly"],
        [94, "walk"], [100, "wild_pitch"], [106, "force_out"],
      ],
    },
    real: {
      name: "실제 중계 (KS 4차전 하이라이트 앞 5분, TVING)",
      video: "videos/ks4_first5min.mp4",
      srt: null,
      roi: "tving",
      // 프레임·해설을 직접 확인해 붙인 정답 (시각 = 스코어보드에 반영된 시각)
      truth: [
        [171.2, "inning_end"], // 1회초 종료
        [214.7, "sac_bunt"], // 3:12 번트 → 리플레이 → 3:34 스코어보드 반영
        [221.7, "walk"], // 3-1에서 볼넷
        [239.7, "infield_fly"], // 1사 1·2루 내야 뜬공 (인필드플라이 상황, 선언 여부는 화면으로 확인 불가)
      ],
    },
    heldout: {
      name: "개발용 2 (5~10분, 1차 held-out으로 쓴 뒤 개선에 사용)",
      video: "videos/ks4_5to10min.mp4",
      srt: null,
      roi: "tving",
      // eval_results/heldout_ground_truth.json — 시스템 결과를 보기 전에 작성
      truth: [
        [18, "walk"], [43, "hbp"], [104, "inning_end"], [122, "strikeout"], [135, "inning_end"], [165, "inning_end"],
        [172, "walk"], [203, "hbp"], [237, "double_play"], [244, "wild_pitch"], [251, "walk"], [288, "inning_end"], [296, "walk"],
      ], // 1차 held-out 때 룰카드가 없어 제외했던 병살(237초)은 카드를 추가했으므로 정답에 포함
    },
    test2: {
      name: "개발용 3 (10~15분, 2차 시험으로 쓴 뒤 v3 개선에 사용)",
      video: "videos/ks4_10to15min.mp4",
      srt: null,
      roi: "tving",
      // eval_results/test2_ground_truth.json — 코드 고정 후, 시스템 결과를 보기 전에 작성
      truth: [
        [21, "infield_fly"], [83, "inning_end"], [98, "walk"], [107, "wild_pitch"], [117, "walk"], [145, "walk"],
        [158, "walk"], [173, "walk"], [207, "strikeout"], [233, "inning_end"], [238, "walk"], [252, "sac_bunt"],
        [259, "walk"], [289, "inning_end"], [296, "strikeout"],
      ],
    },
    test3: {
      name: "3차 시험용 held-out (15~20분, v3 개선 중 열어보지 않음)",
      video: "videos/ks4_15to20min.mp4",
      srt: null,
      roi: "tving",
      // eval_results/test3_ground_truth.json — v3 커밋 후, 시스템 결과를 보기 전에 작성
      truth: [
        [4, "strikeout"], [34, "inning_end"], [42, "hbp"], [72, "walk"], [79, "walk"], [119, "inning_end"],
        [129, "strikeout"], [165, "inning_end"], [229, "inning_end"], [258, "inning_end"], [281, "strikeout"],
      ],
    },
    test4: {
      name: "4차 시험 (다른 경기: KS 5차전 앞 5분, 새 스코어보드 디자인 — 시험 후 v5 개선에 사용)",
      video: "videos/ks5_first5min.mp4",
      srt: null,
      roi: "tving_ks5",
      // eval_results/test4_ground_truth.json — v4 커밋 후, 시스템 결과를 보기 전에 작성
      truth: [
        [146, "strikeout"], [151, "strikeout"], [160, "inning_end"], [206, "strikeout"], [218, "inning_end"],
        [265, "sac_bunt"], [282, "sac_fly"],
      ],
    },
    test5: {
      name: "5차 시험 (다른 경기: KS 3차전 앞 5분, 세 번째 스코어보드 디자인 — 시험 후 v6 개선에 사용)",
      video: "videos/ks3_first5min.mp4",
      srt: null,
      roi: "tving_ks3",
      // eval_results/test5_ground_truth.json — v5 커밋 후, 시스템 결과를 보기 전에 작성
      truth: [[233, "strikeout"], [239, "inning_end"], [270, "walk"]],
    },
    test6: {
      name: "6차 시험 (다른 경기: KS 2차전 5~10분, 5차전과 같은 그래픽 — 시험 후 v7 개선에 사용)",
      video: "videos/ks2_5to10min.mp4",
      srt: null,
      roi: "tving_ks5",
      // eval_results/test6_ground_truth.json — v6 커밋 후, 시스템 결과를 보기 전에 작성
      truth: [
        [93, "inning_end"], [131, "inning_end"], [173, "inning_end"], [196, "force_out"], [205, "double_play"],
        [222, "inning_end"], [256, "tag_up"],
      ],
    },
    test7: {
      name: "7차 시험 (다른 경기: KS 1차전 5~10분, 4차전과 같은 하단 스코어바 — 시험 후 v8 개선에 사용)",
      video: "videos/ks1_5to10min.mp4",
      srt: null,
      roi: "tving",
      // eval_results/test7_ground_truth.json — v7 커밋 후, 시스템 결과를 보기 전에 작성
      truth: [
        [43, "tag_up"], [67, "inning_end"], [93, "inning_end"], [119, "strikeout"], [137, "inning_end"],
        [215, "inning_end"], [222, "walk"], [232, "sac_bunt"], [256, "walk"], [268, "walk"],
      ],
    },
    test8: {
      name: "8차 시험 (다른 시리즈: PO 1차전 KIA vs 삼성 5~10분, 하단 스코어바 — 시험 후 v9 개선에 사용)",
      video: "videos/po1_5to10min.mp4",
      srt: null,
      roi: "tving",
      // eval_results/test8_ground_truth.json — v8 커밋 후, 시스템 결과를 보기 전에 작성
      truth: [[11, "inning_end"], [41, "strikeout"], [45, "strikeout"], [45, "inning_end"], [138, "inning_end"], [191, "inning_end"], [234, "inning_end"]],
    },
    test9a: {
      name: "9차 시험 a (PO 2차전 KIA vs 삼성 5~10분, 새 그래픽)",
      video: "videos/po2_5to10min.mp4",
      srt: null,
      roi: "tving_po2",
      // eval_results/test9a_ground_truth.json — 방식 고정 후, 시스템 결과를 보기 전에 작성
      truth: [[15, "sac_bunt"], [195, "inning_end"], [223, "strikeout"], [244, "inning_end"], [279, "walk"], [287, "hbp"]],
    },
    test9b: {
      name: "9차 시험 b (준PO 2차전 LG vs KIA 5~10분, SBS 제작 새 그래픽)",
      video: "videos/spo2_5to10min.mp4",
      srt: null,
      roi: "sbs",
      // eval_results/test9b_ground_truth.json — 방식 고정 후, 시스템 결과를 보기 전에 작성
      truth: [[116, "inning_end"], [153, "hbp"], [169, "inning_end"], [208, "strikeout"], [270, "inning_end"], [283, "strikeout"], [299, "strikeout"]],
    },
    test9c: {
      name: "9차 시험 c (WC 1차전 두산 vs LG 5~10분, 하단 스코어바)",
      video: "videos/wc1_5to10min.mp4",
      srt: null,
      roi: "tving",
      // eval_results/test9c_ground_truth.json — 방식 고정 후, 시스템 결과를 보기 전에 작성
      truth: [[28, "walk"], [80, "strikeout"], [96, "strikeout"], [142, "strikeout"], [166, "inning_end"], [192, "strikeout"], [207, "inning_end"], [214, "walk"], [241, "stolen_base"], [264, "inning_end"], [270, "strikeout"], [291, "strikeout"]],
    },
  };

  /* ---------- 데이터 준비: 백엔드에서 스코어보드 스텝 + 해설 받기 ---------- */
  async function loadFeed(ds, log, sttSample = 0) {
    const r = await fetch("/api/videos/local", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // 판독값·음성 인식 원문 캐시 (재현성·속도). sttSample: 받아쓰기를 새로 한 별도 표본
      body: JSON.stringify({ video: ds.video, srt: ds.srt, roi: ds.roi, cache: true, stt_sample: sttSample }),
    });
    if (!r.ok) throw new Error((await r.json()).detail);
    const { id } = await r.json();
    const feed = { id, steps: [], segments: [] };
    const t0 = performance.now();
    await new Promise((resolve, reject) => {
      const ws = Api.stream(id, (m) => {
        if (m.type === "step") feed.steps.push({ t: m.t, since: m.since, state: m.state });
        else if (m.type === "stt") feed.segments.push(m);
        else if (m.type === "kgraphic") (feed.k ||= []).push(m.t);
        else if (m.type === "progress") log(`  분석 중 ${m.t}s`);
        else if (m.type === "error") log(`  ⚠ ${m.message}`);
        else if (m.type === "done") {
          ws.close();
          resolve();
        }
      });
      ws.onerror = reject;
    });
    feed.segments.sort((a, b) => a.start - b.start);
    feed.analysisSec = (performance.now() - t0) / 1000;
    return feed;
  }

  /* ---------- 감지 실행 (서비스와 같은 순서: 스텝과 해설 전용 이벤트를 시간순으로) ---------- */
  async function detectAll(feed, mode, vlmLog, extra = {}) {
    const useStt = mode !== "A";
    // 1회 반복 학습: 끊긴 화면의 삼진(R1), K 그래픽(R2)
    const cuts = extra.cut && useStt && FeedLogic.cutStrikeout
      ? feed.steps.map((s, i) => ({ i, c: FeedLogic.cutStrikeout(feed.steps, i, feed.segments) })).filter((x) => x.c) : [];
    const cutSteps = new Set(cuts.map((x) => feed.steps[x.i]));
    const ks = (extra.kg && feed.k) || [];
    const items = [
      ...cuts.map((x) => ({ kind: "cut", t: x.c.t, c: x.c })),
      ...ks.map((t) => ({ kind: "k", t })),
      ...feed.steps.map((s) => ({ kind: "step", t: s.t, step: s })),
      ...(useStt ? feed.segments.filter((g) => FeedLogic.isSttOnlyEvent(feed.steps, g)).map((g) => ({ kind: "seg", t: g.start, seg: g })) : []),
    ].sort((a, b) => a.t - b.t || (a.kind === "step" ? -1 : 1));

    const out = [];
    let state = null;
    let prevT = null;
    let vlmCalls = 0;
    let classifyCalls = 0;
    let lastEv = null; // 직전에 낸 이벤트 (같은 플레이 중복 방지)
    const classifyLog = [];
    const kDone = [];
    for (const it of items) {
      if (it.kind === "cut" || it.kind === "k") {
        if (it.kind === "k" && out.some((e) => e.type === "strikeout" && it.t - e.t <= 6)) continue;
        if (!state) continue;
        if (it.kind === "k") kDone.push(it.t);
        const st = it.kind === "cut" ? it.c.state : state;
        out.push({ t: it.t, type: "strikeout", conf: it.kind === "cut" ? it.c.conf : 0.9, stt: it.c ? it.c.stt : "", step: { t: it.t, state: st }, prev: st, related: [], src: it.kind });
        continue;
      }
      const step = it.kind === "step" ? it.step : { t: it.seg.start, state, stt: it.seg.text };
      const prev = state;
      if (!prev && it.kind === "seg") continue;
      const stt = !useStt ? "" : step.stt != null ? step.stt : FeedLogic.sttFor(feed.segments, step, prev ? prevT : null, LAG);
      // 해설 전용 이벤트(스코어보드 변화 없음)는 서비스와 같이 정확한 키워드로만 판단 → LLM 분류는 스코어보드 스텝에만
      const opts = { fuzzy: mode !== "K", ...extra }; // extra: 기능별 소거용 (예: {against: false})
      state = step.state;
      // (해설 전용 스텝이 '항상' 문장을 소비하지 않게 하는 안은 합성 영상 1.00 → 0.92로 기각 → 자막이 나올 때만 소비)
      // (v3 비교 페이지의 옛 feed.js에는 consumes가 없음 → 예전처럼 항상 소비)
      if (it.kind === "step" || !FeedLogic.consumes || FeedLogic.consumes(state, stt, opts)) prevT = step.t;
      if (!prev) continue;
      const classifyFn = (mode === "B" || mode === "C") && it.kind === "step"
        ? async (text) => {
            classifyCalls++;
            const r = await Api.classify(text);
            if (r.length) classifyLog.push({ t: step.t, ids: r.map((x) => x.id), quotes: r.map((x) => x.quote) });
            return r;
          }
        : null;
      const vlmFn = mode === "C"
        ? async (cands) => {
            vlmCalls++;
            const playT = step.since != null && step.t - step.since > 3 ? step.since + 0.5 : step.t;
            const v = await Api.vlm(feed.id, playT, cands.map((c) => ({ id: c.type, name: RULES[c.type].name })), stt);
            vlmLog.push({ t: step.t, cands: cands.map((c) => c.type), answer: v.confirms[0] || "none", desc: v.desc });
            return v;
          }
        : null;
      opts.last = lastEv;
      if (it.kind === "step" && (cutSteps.has(it.step) || kDone.some((k) => k < step.t && (step.since ?? step.t) >= k - 4 && (step.since ?? step.t) <= k + 4))) opts.noStrikeout = true;
      const res = await Engine.detectAsync(prev, step.state, stt, vlmFn, classifyFn, opts);
      if (res.event) lastEv = { type: res.event.type, state: step.state, sttOnly: it.kind === "seg" };
      if (res.event) out.push({ t: step.t, type: res.event.type, conf: res.event.conf, stt, step, prev, related: res.event.related });
      // 같은 스텝의 두 번째 자막 (예: 이닝 끝 삼진 + 공수교대) — 서비스 화면도 이어서 표시
      if (res.event && extra.also !== false)
        for (const type of res.event.also || []) out.push({ t: step.t, type, conf: res.event.conf, stt, step, prev, related: [] });
    }
    return { events: out, vlmCalls, classifyCalls, classifyLog };
  }

  /* ---------- 채점 ---------- */
  function score(truth, events) {
    const used = new Set();
    const rows = [];
    let tp = 0;
    for (const [t, type] of truth) {
      const i = events.findIndex((e, k) => !used.has(k) && e.type === type && Math.abs(e.t - t) <= TOL);
      if (i >= 0) {
        used.add(i);
        tp++;
        rows.push({ t, type, result: "TP", got: events[i] });
      } else {
        const near = events.find((e) => Math.abs(e.t - t) <= TOL);
        rows.push({ t, type, result: "FN", got: near || null });
      }
    }
    events.forEach((e, k) => {
      if (!used.has(k)) rows.push({ t: e.t, type: e.type, result: "FP", got: e });
    });
    const fp = events.length - tp;
    const fn = truth.length - tp;
    const p = events.length ? tp / events.length : 0;
    const r = truth.length ? tp / truth.length : 0;
    return { tp, fp, fn, p, r, f1: p + r ? (2 * p * r) / (p + r) : 0, rows: rows.sort((a, b) => a.t - b.t) };
  }

  /* ---------- 실험 2: 자막 방식 비교 ---------- */
  function changeText(p, c) {
    // app.js describeChange와 같은 사실 문장 (평가 페이지에서는 app.js를 쓰지 않으므로 동일하게 계산)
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
      const left = [0, 1, 2].filter((i) => p.bases[i] && !c.bases[i]);
      const arrived = [0, 1, 2].filter((i) => !p.bases[i] && c.bases[i]);
      if (left.length === 1 && arrived.length === 1 && arrived[0] > left[0]) parts.push(`${left[0] + 1}루 주자가 ${arrived[0] + 1}루로 진루`);
    }
    if (p.half !== c.half || p.inning !== c.inning) parts.push("공수교대");
    return parts.join(", ") || "스코어보드 변화 없음";
  }

  async function captionRun(ev, mode, level = "beginner") {
    const r = RULES[ev.type];
    const template = Captioner.generate({ ...ev, related: [] }, ev.step.state, ev.prev, level).text;
    const t0 = performance.now();
    const resp = await fetch("/api/caption", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        level, mode, event_id: ev.type, event_name: r.name, conf: ev.conf,
        state_text: Captioner.stateText(ev.step.state), prev_text: Captioner.stateText(ev.prev), stt: ev.stt || "",
        rule_ref: r.ref, rule_detail: `${r.beginner.detail} ${r.intermediate.detail}`, template,
        change_text: changeText(ev.prev, ev.step.state), prev_bases: ev.prev.bases, cur_bases: ev.step.state.bases,
      }),
    });
    const sec = (performance.now() - t0) / 1000;
    if (!resp.ok) return { mode, type: ev.type, error: (await resp.json()).detail, sec };
    const j = await resp.json();
    return {
      mode, t: ev.t, type: ev.type, sec,
      shown: j.verified === false ? template : j.subtitle, // 실제로 화면에 나가는 자막
      ai: j.subtitle, detail: j.detail, verified: j.verified,
      reject: j.verify ? j.verify.reason : null, raw_lead: j.raw_lead || null,
    };
  }

  return { DATASETS, TOL, loadFeed, detectAll, score, captionRun };
})();
