/**
 * 기본 플레이 설명 (docs/반복학습/2회_기본플레이.md)
 * 18종 규칙이 감지되지 않은 스코어보드 변화에 '안타·홈런·땅볼/뜬공 아웃·실책' 설명을 붙임.
 * 판단: 2026 정규시즌 기록에서 배운 확률(plays_model.js) + 해설 낱말 (종류 구분용)
 */
const Plays = (() => {
  const M = PLAYS_MODEL;
  const SHOW = 0.6;
  function forward(c) {
    const h = M.b0.slice();
    let off = 0;
    c.forEach((v, j) => {
      const row = (off + v) * M.h;
      for (let k = 0; k < M.h; k++) h[k] += M.W0[row + k];
      off += Learned.SIZES[j];
    });
    const z = M.b1.slice();
    for (let k = 0; k < M.h; k++) if (h[k] > 0) for (let o = 0; o < M.n; o++) z[o] += h[k] * M.W1[k * M.n + o];
    const mx = Math.max(...z), e = z.map((x) => Math.exp(x - mx)), s = e.reduce((a, b) => a + b, 0);
    return Object.fromEntries(M.cls.map((id, i) => [id, e[i] / s]));
  }
  const probs = (p, c) => {
    const x = Learned.cats(p, c);
    return x && forward(x);
  };
  const W = {
    home_run: /홈런|호런|투런|쓰리런|담장을? ?넘|넘어갑니다/,
    hit: /안타|한타|안탈|2루타|3루타|적시타|빠져나|앞에 떨어|뺍니다/,
    ground_out: /땅볼|땅벌|바운드|1루에서|1루로|일로 |베이스 ?터치|직접 처리/,
    fly_out: /뜬 ?공|떴습니다|플라이|파울 ?라인|좌익수|중견수|우익수|중견|뻗어|잡힙니다|워닝/,
    error: /실책|에러|악송구|놓치|놓쳤|빠트|빠뜨/,
  };
  /**
   * @returns {type, conf, ocr, stt} | null
   * 다른 규칙(삼진·볼넷 등)일 수 있으면(확률 0.6 미만) 내지 않음
   */
  function basic(prev, cur, stt = "") {
    if (/비디오 ?판독/.test(stt)) return { type: "video_review", conf: 0.8, ocr: [], stt: ["'비디오 판독'"], related: [], also: [] };
    // 다음 타자의 투구가 이미 진행됐으면 화면에 안 나온 타석 → 설명하지 않음 (편집으로 건너뜀)
    const p = prev && cur && prev !== cur && cur.balls + cur.strikes <= 1 ? probs(prev, cur) : null;
    if (!p) return null;
    const bump = (re, v) => (re.test(stt) ? 1 - (1 - v) * 0.4 : v);
    const hit = p.single + p.double + p.triple, out = p.field_out + p.fielders_choice;
    const inPlay = W.ground_out.test(stt) || W.fly_out.test(stt);
    const err = W.error.test(stt) && cur.outs === prev.outs ? 0.7 : 0;
    const best = [
      ["home_run", bump(W.home_run, p.home_run)],
      ["error", err],
      ["hit", err && !W.hit.test(stt) ? 0 : bump(W.hit, hit)],
      // 2스트라이크 뒤 아웃은 삼진과 반반이라, 공이 인플레이됐다는 해설이 있어야 넘음
      ["out", inPlay ? 1 - (1 - out) * 0.4 : out],
    ].sort((a, b) => b[1] - a[1])[0];
    if (best[1] < SHOW) return null;
    let type = best[0];
    if (type === "out") {
      const a = stt.search(W.ground_out), b = stt.search(W.fly_out);
      type = a >= 0 && (b < 0 || a <= b) ? "ground_out" : b >= 0 ? "fly_out" : "field_out";
    }
    const m = W[type] && W[type].exec(stt);
    return { type, conf: Math.min(best[1], 0.99), ocr: [`기록 확률 ${(best[1] * 100).toFixed(0)}%`], stt: m ? [`'${m[0]}'`] : [], related: [], also: [] };
  }
  return { basic, probs };
})();
