/**
 * 라이브 피드 공통 규칙 — 서비스 화면(app.js)과 평가 페이지(eval.js)가 똑같이 사용
 *  - 스텝마다 어떤 해설 문장을 근거로 쓸지
 *  - 어떤 해설 문장을 '해설 전용 이벤트'(스코어보드 변화 없음)로 따로 처리할지
 */
const FeedLogic = (() => {
  const LAG = 2.5; // 스코어보드 변화 뒤 몇 초까지의 해설을 그 스텝의 근거로 볼지 (app.js·eval.js 공통)
  const LONG = 6; // 이보다 긴 음성 인식 구간은 시작 시각을 믿지 않음
  /**
   * 스텝 판단에 쓸 해설의 시작 시각.
   * 보통은 스코어보드 변화 6초 전부터. 리플레이 등으로 스코어보드가 한동안 안 보였다면(since가 한참 전)
   * 실제 플레이는 since 무렵이므로 그 8초 전부터 (실제 영상: 번트 해설 → 13초 리플레이 → 스코어보드 갱신)
   */
  function sttWindowStart(step) {
    const since = step.since != null ? step.since : step.t;
    return step.t - since > 3 ? since - 8 : step.t - 6;
  }

  /** 직전 스텝 이후에 '시작된' 해설만 모아 판단 근거로 사용 (앞 장면 해설이 섞이지 않게) */
  function sttFor(segments, step, prevT, lag) {
    const lo = prevT == null ? -Infinity : prevT;
    const from = Math.max(lo, sttWindowStart(step));
    // 음성 인식이 여러 문장을 한 구간(예: 164.6~182.6초)으로 묶으면 시작 시각이 실제 발화보다 한참 앞섬
    // → 긴 구간(LONG초 초과)은 '끝'이 판단 범위에 걸치면 포함 (4차 시험: 1루 땅볼 해설이 앞 투구 스텝에만 붙어 삼진 오감지)
    const inWindow = (s) => s.start > from || (s.end - s.start > LONG && s.start > lo && s.end > from);
    return segments
      .filter((s) => inWindow(s) && s.start <= step.t + lag)
      .map((s) => s.text)
      .join(" ");
  }

  /**
   * 어떤 스코어보드 스텝의 해설 범위에 들어가는 문장이면 그 스텝이 처리
   * → 해설 전용 이벤트로 중복 처리하지 않음 (보통은 스텝 ±3초, 리플레이 공백 뒤 스텝은 since-8초부터)
   */
  function claimedByStep(steps, seg) {
    // 끝은 스텝이 실제로 근거로 쓰는 범위(sttFor, t+LAG)와 맞춤 — 예전엔 '처리함' 범위가 t+3초, 사용 범위는 t+2.5초라
    // 그 0.5초 사이에 시작한 문장이 어디에도 쓰이지 않았음 (3차 시험 '루킹 삼진' 해설이 사라진 원인)
    // 시작은 3초 전까지만: 그보다 앞선 문장은 '직전 투구에 대한 해설'일 수 있어 해설 전용 이벤트로 따로 판단
    // (sttFor의 6초와 같게 하면 합성 영상에서 2S 이후 파울 해설이 다음 스텝에 흡수됨 → 실험으로 확인)
    return steps.some((s) => {
      const gap = s.since != null && s.t - s.since > 3;
      return seg.start >= (gap ? sttWindowStart(s) : s.t - 3) && seg.start <= s.t + LAG;
    });
  }

  /** 해설 전용 이벤트로 처리할 문장인지 */
  const isSttOnlyEvent = (steps, seg) => !claimedByStep(steps, seg) && Engine.hasRuleKeyword(seg.text);

  /**
   * 해설 전용 스텝이 그 문장을 '소비'할지 (= 다음 스코어보드 스텝의 해설 범위 시작을 이 시각으로 당길지)
   * 자막이 나오지 않는 문장(스코어보드 일치 확인에서 탈락)은 소비하지 않음
   * (4차 시험: "희생번트를 성공" 문장이 해설 전용으로 탈락하고도 소비되어, 3초 뒤 번트 결과 스텝이 '번트' 근거를 잃음)
   */
  const consumes = (state, text, opts = {}) => opts.consume === false || !!Engine.detect(state, state, text, null, false, opts).event;

  /**
   * 화면이 끊긴 채 이닝이 바뀐 스텝에서, 끊기기 직전 2스트라이크 타석의 삼진 (R1, opts.cut)
   * 시각은 직전 상태가 마지막으로 보인 since — 다음 점수판(step.t)은 다음 이닝이라 10~25초 늦음
   */
  function cutStrikeout(steps, i, segments) {
    const p = steps[i - 1], s = steps[i];
    if (!p || !s || s.since == null || p.state.strikes !== 2) return null;
    if (p.state.inning === s.state.inning && p.state.half === s.state.half) return null;
    if (s.t - s.since <= 3) return null;
    let best = null;
    for (const g of segments) {
      if (g.start < s.since - 8 || g.start > Math.min(s.since + 10, s.t)) continue;
      const conf = Engine.strikeoutSaid(g.text);
      if (conf && (!best || conf > best.conf)) best = { conf, text: g.text };
    }
    // 기록(2026 정규시즌): 2스트라이크에서 세 번째 아웃이 되면 53.5%가 삼진 → 0.5와 합침
    return best && { t: s.since, stt: best.text, conf: 1 - 0.5 * (1 - best.conf), state: p.state };
  }

  return { LAG, cutStrikeout, sttWindowStart, sttFor, claimedByStep, isSttOnlyEvent, consumes };
})();
