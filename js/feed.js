/**
 * 라이브 피드 공통 규칙 — 서비스 화면(app.js)과 평가 페이지(eval.js)가 똑같이 사용
 *  - 스텝마다 어떤 해설 문장을 근거로 쓸지
 *  - 어떤 해설 문장을 '해설 전용 이벤트'(스코어보드 변화 없음)로 따로 처리할지
 */
const FeedLogic = (() => {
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
    const from = Math.max(prevT == null ? -Infinity : prevT, sttWindowStart(step));
    return segments
      .filter((s) => s.start > from && s.start <= step.t + lag)
      .map((s) => s.text)
      .join(" ");
  }

  /**
   * 어떤 스코어보드 스텝의 해설 범위에 들어가는 문장이면 그 스텝이 처리
   * → 해설 전용 이벤트로 중복 처리하지 않음 (보통은 스텝 ±3초, 리플레이 공백 뒤 스텝은 since-8초부터)
   */
  function claimedByStep(steps, seg) {
    return steps.some((s) => {
      const gap = s.since != null && s.t - s.since > 3;
      return seg.start >= (gap ? sttWindowStart(s) : s.t - 3) && seg.start <= s.t + 3;
    });
  }

  /** 해설 전용 이벤트로 처리할 문장인지 */
  const isSttOnlyEvent = (steps, seg) => !claimedByStep(steps, seg) && Engine.hasRuleKeyword(seg.text);

  return { sttWindowStart, sttFor, claimedByStep, isSttOnlyEvent };
})();
