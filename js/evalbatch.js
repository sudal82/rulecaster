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
  return { run, report, feed, cache };
})();
