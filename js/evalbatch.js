/**
 * 개발용 일괄 평가 (eval.html 콘솔에서 사용): 캐시된 피드로 여러 데이터·모드를 한 번에 채점
 *   await EvalBatch.report(["A","K","F"])                 // 실제 중계 9구간(6경기) 합산 + 합성
 *   (기능 끄기 옵션: against, consistency, dedup, sacOut, sacPre, consume, also, forced, countBack)
 *   await EvalBatch.report(["F"], {against: false})        // 기능 하나 끄고 비교 (소거 실험)
 *   await EvalBatch.report(["F"], {}, keys, 1)             // 음성 인식 다른 표본(받아쓰기를 새로 한 것)으로
 */
const EvalBatch = (() => {
  const cache = {};
  async function feed(key, sample = 0) {
    const id = `${key}#${sample}`;
    if (!cache[id]) cache[id] = await Eval.loadFeed(Eval.DATASETS[key], () => {}, sample);
    return cache[id];
  }
  async function run(keys, modes = ["A", "K", "F"], opts = {}, sample = 0) {
    const out = { total: {} };
    for (const key of keys) {
      const f = await feed(key, key === "synthetic" ? 0 : sample);
      out[key] = {};
      for (const m of modes) {
        const { events } = await Eval.detectAll(f, m, [], opts);
        const s = Eval.score(Eval.DATASETS[key].truth, events);
        out[key][m] = {
          tp: s.tp, fp: s.fp, fn: s.fn, f1: +s.f1.toFixed(2),
          errors: s.rows.filter((r) => r.result !== "TP").map((r) => `${r.result} ${r.t.toFixed(0)} ${r.type}${r.got && r.result === "FN" ? "→" + r.got.type : ""}`),
        };
        const T = (out.total[m] ||= { tp: 0, fp: 0, fn: 0 });
        T.tp += s.tp; T.fp += s.fp; T.fn += s.fn;
      }
    }
    for (const T of Object.values(out.total)) T.f1 = +((2 * T.tp) / (2 * T.tp + T.fp + T.fn)).toFixed(3);
    return out;
  }
  /** 실제 중계 구간 합산 + 합성: 모드별 총 F1, 데이터별 F1, (첫 모드의) 오류 목록 */
  async function report(modes = ["F"], opts = {}, keys = ["real", "heldout", "test2", "test3", "test4", "test5", "test6", "test7", "test8"], sample = 0) {
    await Api.init();
    const r = await run(keys, modes, opts, sample);
    const syn = await run(["synthetic"], ["F"], opts);
    return {
      total: Object.fromEntries(Object.entries(r.total).map(([m, T]) => [m, `${T.f1} (tp${T.tp} fp${T.fp} fn${T.fn})`])),
      per: Object.fromEntries(keys.map((k) => [k, modes.map((m) => r[k][m].f1).join(" / ")])),
      synthetic: syn.total.F.f1,
      errors: Object.fromEntries(keys.map((k) => [k, r[k][modes[0]].errors.join(", ")])),
    };
  }
  /* ---------- 해설 결합 실험 (docs/시험/결합_계획.md) ----------
   *   await EvalBatch.fusion()      // 경기 하나 빼기: 기존 / 학습+옛 식 / 학습+우도비
   */
  const GAMES = { ks4: ["real", "heldout", "test2", "test3"], ks5: ["test4"], ks3: ["test5"], ks2: ["test6"], ks1: ["test7"], po1: ["test8"] };
  const EVS = ["exact", "fuzzy", "against", "none"];
  const ONE = { exact: 1, fuzzy: 1, against: 1, none: 1 };
  /** 점수판 후보마다 (해설 근거 종류, 그 규칙이 맞는지) */
  async function samples(key, sample = 0) {
    const f = await feed(key, sample), got = [], orig = Engine.detectAsync;
    Engine.detectAsync = async (p, c, ...rest) => {
      const r = await orig(p, c, ...rest);
      const step = f.steps.find((x) => x.state === c);
      if (step && p !== c) for (const x of r.candidates) if (x.ev) got.push({ key, t: step.t, type: x.type, ev: x.ev, prior: x.prior });
      return r;
    };
    try {
      await Eval.detectAll(f, "F", [], { learned: true, lr: ONE });
    } finally {
      Engine.detectAsync = orig;
    }
    const near = (g) => Eval.DATASETS[key].truth.filter(([t, y]) => y === g.type && Math.abs(t - g.t) <= Eval.TOL);
    for (const g of got) {
      const n = near(g);
      // 같은 정답에 후보가 여럿이면 가장 가까운 하나만 '맞음', 나머지는 세지 않음
      const best = n.some(([t]) => !got.some((h) => h !== g && h.type === g.type && Math.abs(h.t - t) < Math.abs(g.t - t)));
      g.y = n.length ? (best ? 1 : null) : 0;
    }
    return got.filter((g) => g.y !== null);
  }
  function fitLR(S) {
    const n = (y, e) => S.filter((s) => s.y === y && (e == null || s.ev === e)).length;
    const table = Object.fromEntries(EVS.map((e) => [e, [n(1, e), n(0, e)]]));
    const lr = Object.fromEntries(EVS.map((e) => [e, (n(1, e) + 1) / (n(1) + 4) / ((n(0, e) + 1) / (n(0) + 4))]));
    return { table, lr };
  }
  const sum = (rs) => {
    const T = { tp: 0, fp: 0, fn: 0 };
    for (const r of rs) for (const k of ["tp", "fp", "fn"]) T[k] += r[k];
    return `${((2 * T.tp) / (2 * T.tp + T.fp + T.fn)).toFixed(3)} (${T.tp}/${T.fp}/${T.fn})`;
  };
  async function fusion(sample = 0) {
    await Api.init();
    const keys = Object.values(GAMES).flat();
    const S = [];
    for (const k of keys) S.push(...(await samples(k, sample)));
    const out = { all: fitLR(S), logo: {}, total: {}, per: {}, errors: {} };
    const one = async (k, m, o) => {
      const { events } = await Eval.detectAll(await feed(k, sample), m, [], o);
      return Eval.score(Eval.DATASETS[k].truth, events);
    };
    const arms = { 기존: () => ({}), "학습+옛식": () => ({ learned: true }) };
    for (const tau of [0.5, 0.4, 0.6]) arms[`학습+우도비@${tau}`] = (lr) => ({ learned: true, lr, tau });
    const rows = {};
    for (const [g, ks] of Object.entries(GAMES)) {
      const { lr } = fitLR(S.filter((s) => !ks.includes(s.key)));
      out.logo[g] = Object.fromEntries(Object.entries(lr).map(([k, v]) => [k, +v.toFixed(2)]));
      for (const k of ks)
        for (const [name, mk] of Object.entries(arms))
          for (const m of ["F", "A"]) {
            const r = await one(k, m, mk(lr));
            (rows[`${m} ${name}`] ||= []).push(r);
            if (m === "F" && (name === "기존" || name.endsWith("@0.5"))) ((out.errors[name] ||= {})[k] = r.rows.filter((x) => x.result !== "TP").map((x) => `${x.result} ${x.t.toFixed(0)} ${x.type}`));
          }
    }
    for (const [k, v] of Object.entries(rows)) out.total[k] = sum(v);
    for (const [name, mk] of Object.entries(arms)) out.total[`합성 F ${name}`] = sum([await one("synthetic", "F", mk(out.all.lr))]);
    return out;
  }

  /** 반복 학습 1회 (docs/반복학습/1회_삼진.md) */
  const R_ARMS = { v9: {}, R1: { cut: true }, R2: { kg: true }, R3: { sttK: true }, "R1+R2": { cut: true, kg: true }, "R1+R2+R3": { cut: true, kg: true, sttK: true } };
  async function round1(keys, sample = 0, modes = ["F"]) {
    await Api.init();
    const out = {};
    for (const m of modes)
      for (const [name, o] of Object.entries(R_ARMS)) {
        const rows = [], sk = { tp: 0, fp: 0, fn: 0 }, diff = {};
        for (const k of keys) {
          const f = await feed(k, sample);
          const { events } = await Eval.detectAll(f, m, [], o);
          const s = Eval.score(Eval.DATASETS[k].truth, events);
          rows.push(s);
          for (const r of s.rows) if (r.type === "strikeout") sk[r.result.toLowerCase()]++;
          const tag = (r) => `${r.result} ${r.t.toFixed(0)} ${r.type}`;
          diff[k] = s.rows.map(tag);
        }
        out[`${m} ${name}`] = { total: sum(rows), strikeout: sum([sk]), diff };
      }
    const base = (m) => out[`${m} v9`].diff;
    for (const [key, v] of Object.entries(out)) {
      const b = base(key[0]);
      v.changes = key.endsWith("v9") ? undefined : Object.fromEntries(Object.entries(v.diff).map(([k, r]) => [k, [...b[k].filter((x) => !r.includes(x)).map((x) => "- " + x), ...r.filter((x) => !b[k].includes(x)).map((x) => "+ " + x)]]).filter(([, x]) => x.length));
    }
    for (const v of Object.values(out)) delete v.diff;
    return out;
  }

  return { run, report, round1, feed, cache, samples, fitLR, fusion };
})();
