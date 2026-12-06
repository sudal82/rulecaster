/**
 * RuleCaster 엔진
 *
 *  GameState(스코어보드 OCR 결과) + 해설 STT 텍스트 → 이벤트 감지 → (필요 시 VLM) → 자막 생성
 *
 *  - Detector   : 상태 변화(diff) 규칙 + 해설 키워드로 이벤트 후보와 신뢰도 계산
 *  - VLM 게이트 : 신뢰도가 애매할 때만 키프레임 분석 요청 (비용 절감)
 *  - Predictor  : 현재 상태만으로 "곧 나올 수 있는 규칙"을 예고
 *  - Captioner  : 룰카드 + 상태로 자막 생성 (실서비스에서는 LLM 호출 지점)
 */

const Engine = (() => {
  const SHOW_THRESHOLD = 0.6; // 이 이상이면 자막 표시
  const VLM_THRESHOLD = 0.8; // 이 미만이면 VLM 호출

  const combine = (a, b) => 1 - (1 - a) * (1 - b);
  const sameBases = (a, b) => a.bases.every((v, i) => v === b.bases[i]);
  const runnerCount = (s) => s.bases.filter(Boolean).length;
  const baseSum = (s) => s.bases.reduce((acc, v, i) => acc + (v ? i + 1 : 0), 0);
  const runs = (s) => s.score.away + s.score.home;
  const countReset = (s) => s.balls === 0 && s.strikes === 0;

  /** 상태 변화 규칙: 스코어보드만으로 추정 가능한 이벤트 */
  /** 볼넷·사구 때 밀려나는 주자 위치가 c에 다 있는지 (밀어내기 득점은 그래픽이 늦게 반영될 수 있어 득점 수는 보지 않음) */
  function forcedOk(p, c) {
    const need = [true, p.bases[0], p.bases[0] && p.bases[1]];
    return need.every((v, i) => !v || c.bases[i]);
  }

  /** 해설이 '지금 삼진이 났다'고 말하는지 — 정확 0.6, 발음 유사 0.5 (docs/반복학습/1회_삼진.md) */
  const K_SAID = /(헛?스윙|루킹|[삼3]구|연속)\s*(으로\s*)?삼진|탈?삼진\s*(아웃|처리|으로|입니다|!|\.|$)|\d+\s*번째\s*(탈)?삼진|스트라이크\s*아웃/;
  function strikeoutSaid(text, fuzzy = true) {
    const t = text.replace(/[3삼]\s?(진|전)(?![가-힣])/g, "삼진");
    if ((RULES.strikeout.against || []).some((w) => t.includes(w))) return 0;
    if (K_SAID.test(t)) return 0.6;
    if (!fuzzy) return 0;
    const tj = jamo(t);
    return ["스윙삼진", "삼진아웃", "헛스윙삼진"].some((k) => fuzzyHit(k, tj)) ? 0.5 : 0;
  }

  function diffRules(p, c, stt, opts = {}) {
    // 실제 중계 스코어보드는 3아웃 직후 바로 다음 반 이닝으로 넘어감
    if (c.inning !== p.inning || c.half !== p.half) {
      return p.outs < 3 ? [["inning_end", 0.62, "이닝/초말 변경"]] : [];
    }
    const out = [];
    const outsGain = c.outs - p.outs;
    const outsUp = outsGain === 1;
    const outsSame = outsGain === 0;
    const scored = runs(c) - runs(p);
    const advanced =
      runnerCount(c) + scored === runnerCount(p) && baseSum(c) + scored * 4 > baseSum(p);
    const countSame = c.balls === p.balls && c.strikes === p.strikes;

    if (c.strikes === p.strikes + 1 && /파울/.test(stt)) out.push(["foul", 0.85, "S +1 & 해설 '파울'"]);
    if (p.strikes === 2 && c.strikes === 2 && c.balls === p.balls && outsSame && /파울|커트/.test(stt))
      out.push(["foul_two_strike", 0.9, "2S 유지 & 해설 '파울'"]);
    if (p.strikes === 2 && countReset(c) && outsUp && sameBases(p, c))
      out.push(["strikeout", 0.7, "2S → 카운트 리셋, 아웃 +1"]);
    // 리플레이 뒤 다음 타자의 카운트가 이미 진행된 채 보이는 경우: 카운트가 '뒤로' 가면 새 타석 (8차 시험: 2-2 → 1-2, 아웃 +1)
    // 0-0 확인보다 약하게 — 해설 근거와 합쳐져야 확실히 표시됨
    const countBack = !countReset(c) && (c.balls < p.balls || c.strikes < p.strikes);
    if (opts.countBack !== false && p.strikes === 2 && countBack && outsUp && sameBases(p, c))
      out.push(["strikeout", 0.5, "2S → 다음 타자 카운트, 아웃 +1 (리플레이 뒤)"]);
    // 하이라이트 편집으로 다음 아웃까지 한 번에 반영되는 경우 (held-out에서 아웃 0→2로 바뀐 삼진)
    if (p.strikes === 2 && countReset(c) && outsGain === 2 && sameBases(p, c))
      out.push(["strikeout", 0.5, "2S → 리셋, 아웃 +2 (편집으로 합쳐짐)"]);
    // 아웃 2개 + 주자 감소 → 병살
    if (outsGain === 2 && runnerCount(p) >= 1 && runnerCount(c) < runnerCount(p) && !scored)
      out.push(["double_play", 0.6, "아웃 +2 & 주자 감소"]);
    if (p.strikes === 2 && countReset(c) && outsSame && c.bases[0] && !p.bases[0])
      out.push(["dropped_third_strike", 0.5, "2S → 리셋, 아웃 불변, 타자 1루 출루"]);
    // 볼넷·사구는 '밀려나는' 주자가 반드시 한 베이스씩 감 (1·2루에서 볼넷이면 만루) — 안 그러면 안타·그래픽 지연 등 다른 플레이
    // (5차 시험: 1·2루 3-1에서 안타, 주자 표시가 그대로인 채 카운트만 0-0 → 볼넷 오감지)
    const forced = opts.forced === false || forcedOk(p, c);
    if (p.balls === 3 && countReset(c) && outsSame && c.bases[0] && forced) {
      out.push(["walk", 0.7, "3B → 리셋, 타자 1루 출루"]);
      // 3볼에서 몸에 맞는 공도 같은 모양 (3차 시험 3-2 사구) → 해설 근거가 있을 때만 이기도록 낮게
      out.push(["hbp", 0.3, "3B → 리셋, 타자 출루 (사구도 같은 모양)"]);
    }
    // 카운트 초기화는 요구하지 않음: 하이라이트 영상은 편집으로 다음 타자의 투구가 이미 진행된 뒤에 스코어보드가 다시 보임
    if (outsUp && sameBases(p, c) && p.outs < 2 && p.bases[0] && p.bases[1])
      out.push(["infield_fly", 0.5, "1·2루 & 2아웃 전, 주자 불변 아웃"]);
    // 카운트 그대로 + 주자 진루: 도루가 가장 흔하고, 보크·폭투는 해설 근거가 있어야 표시되도록 낮게
    // (held-out에서 '보크' 단독 후보를 VLM이 확정해 오감지 2건 → 사전 확률을 현실에 맞춤)
    if (advanced && outsSame && countSame) {
      out.push(["stolen_base", 0.45, "카운트 불변, 주자 진루"]);
      out.push(["balk", 0.3, "카운트 불변, 주자 전원 진루"]);
      out.push(["wild_pitch", 0.3, "카운트 불변, 주자 진루 (카운트는 앞서 반영됐을 수 있음)"]);
    }
    if (advanced && outsSame && c.balls === p.balls + 1) {
      out.push(["wild_pitch", 0.45, "볼 +1 & 주자 진루"]);
      out.push(["stolen_base", 0.3, "볼 +1 & 주자 진루"]);
    }
    // 만루에서 1점 + 만루 유지 + 아웃 그대로 → 밀어내기 (볼넷 또는 몸에 맞는 공)
    const loaded = (s) => s.bases.every(Boolean);
    if (loaded(p) && loaded(c) && scored === 1 && outsSame && p.balls < 3) {
      out.push(["hbp", 0.45, "만루 밀어내기 (3볼 아님)"]);
      out.push(["walk", 0.3, "만루 밀어내기"]);
    }
    // 아웃 없이 타자가 1루에 나가고 기존 주자는 밀려남, 3볼도 아님 → 몸에 맞는 공 후보 (안타와 구분은 해설로)
    if (outsSame && countReset(c) && c.bases[0] && p.balls < 3 && runnerCount(c) + scored === runnerCount(p) + 1 && !(loaded(p) && loaded(c)))
      out.push(["hbp", 0.35, "3볼 아닌데 타자 출루"]);
    // 아웃 +1인데 1루 주자 자리는 그대로 → 선행 주자 포스아웃 + 타자 1루 (야수 선택). 뜬공 아웃도 같은 모양이라 해설 근거가 있어야 표시되게 낮게
    if (outsUp && countReset(c) && sameBases(p, c) && p.bases[0] && p.strikes < 2 && !scored)
      out.push(["force_out", 0.4, "아웃 +1, 1루 주자 자리 그대로 (타자·주자 교체 가능)"]);
    if (outsUp && scored > 0 && p.bases[2] && p.outs < 2)
      out.push(["sac_fly", 0.7, "아웃 +1 & 3루 주자 득점"], ["tag_up", 0.5, "아웃 후 진루"]);
    // 타자 아웃 + 기존 주자 전원 진루 (득점 없이) → 희생번트 후보 (땅볼 진루타와 구분하려면 해설 '번트'가 필요)
    if (outsUp && !scored && p.outs < 2 && runnerCount(p) > 0 && runnerCount(c) === runnerCount(p) && baseSum(c) > baseSum(p))
      out.push(["sac_bunt", 0.45, "아웃 +1 & 주자 진루"]);
    if (c.outs === 3) out.push(["inning_end", 0.55, "아웃 3"]);
    return out;
  }

  /* ---------- 발음 기반 키워드 매칭 ----------
   * held-out 평가에서 음성 인식이 "몸에 맞는 볼"→"못 맞는 본", "번트"→"범트"처럼 비슷한 발음으로 잘못 적어
   * 정확한 키워드가 하나도 맞지 않았음. 7B LLM에게 교정·분류를 시켜도 해결되지 않아(오히려 없는 말을 지어냄),
   * 한글을 초성·중성·종성(자모)으로 풀어 편집 거리로 비교하는 결정적 방법을 사용.
   */
  const SINO = { 0: "영", 1: "일", 2: "이", 3: "삼", 4: "사", 5: "오", 6: "육", 7: "칠", 8: "팔", 9: "구" };
  function jamo(text) {
    let out = "";
    for (const ch of text.replace(/\d/g, (d) => SINO[d])) {
      const code = ch.charCodeAt(0) - 0xac00;
      if (code >= 0 && code < 11172) {
        out += String.fromCharCode(0x1100 + Math.floor(code / 588), 0x1161 + Math.floor((code % 588) / 28));
        if (code % 28) out += String.fromCharCode(0x11a7 + (code % 28));
      }
    }
    return out; // 한글 외 문자·공백은 버림
  }
  /** 키워드(k)와 문장(t)의 '가장 비슷한 부분'의 편집 거리 (Sellers 알고리즘) */
  function substringDistance(k, t) {
    let prev = Array.from({ length: t.length + 1 }, () => 0);
    for (let i = 1; i <= k.length; i++) {
      const cur = [i];
      for (let j = 1; j <= t.length; j++) {
        cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (k[i - 1] === t[j - 1] ? 0 : 1));
      }
      prev = cur;
    }
    return Math.min(...prev);
  }
  const jamoCache = new Map();
  function fuzzyHit(keyword, textJamo) {
    let kj = jamoCache.get(keyword);
    if (kj == null) jamoCache.set(keyword, (kj = jamo(keyword)));
    // 너무 짧은 말은 오탐이 커서 제외. 발음 유사 일치는 신뢰도 0.5라 단독으로는 표시 기준(0.6)을 못 넘고
    // 반드시 스코어보드 변화와 함께여야 자막이 나옴 → 오탐 피해가 제한됨
    if (kj.length < 5) return null;
    const sim = 1 - substringDistance(kj, textJamo) / kj.length;
    const need = kj.length >= 8 ? 0.7 : 0.8; // 짧을수록 엄격하게 (예: '삼진'↔'선진' 0.67은 불통과)
    return sim >= need ? sim : null;
  }

  /**
   * 해설 키워드 규칙
   *  - 정확히 일치: 0.6
   *  - 발음이 비슷함(fuzzy): 0.5 — 음성 인식 오타 대응
   */
  function keywordRules(stt, fuzzy = false) {
    const out = [];
    // '4사구'·'사사구'(볼넷+사구 합계 기록)는 몸에 맞는 공 키워드 '사구'와 겹침 (3차 시험: 기록 언급이 사구로 오감지)
    stt = stt.replace(/4\s?사구|사사구/g, " ");
    // "삼진 두 개와 …", "볼넷 2개" 같은 개수 세기는 이닝 정리·기록 언급 (음성 인식 표본 2에서 공수교대를 삼진으로 오감지)
    stt = stt.replace(/(삼진|볼넷|사구|번트|도루|폭투)\s?(\d+|한|두|세|네|다섯|여섯)\s?(개|번|차례)/g, " ");
    const tj = fuzzy ? jamo(stt) : "";
    for (const [id, rule] of Object.entries(RULES)) {
      const hit = rule.keywords.find((k) => stt.includes(k));
      if (hit) {
        out.push([id, 0.6, `'${hit}'`]);
        continue;
      }
      if (!fuzzy) continue;
      let best = null;
      for (const k of rule.keywords) {
        const sim = fuzzyHit(k, tj);
        if (sim && (!best || sim > best.sim)) best = { k, sim };
      }
      if (best) out.push([id, 0.5, `발음 유사 '${best.k}' ${(best.sim * 100).toFixed(0)}%`]);
    }
    return out;
  }

  /**
   * 1단계: 후보 점수 계산
   * llmIds: LLM 해설 분류기 결과 [{id, quote}] — 음성 인식 오타("못 맞는 본")에도 문맥으로 규칙을 찾아냄.
   *         정확한 키워드와 같은 규칙이면 중복 가산하지 않음 (해설이라는 같은 근거이므로)
   */
  function score(prev, cur, stt, llmIds = [], opts = {}) {
    const cand = {};
    const add = (src) => ([id, conf, why]) => {
      const c = (cand[id] ||= { type: id, conf: 0, ocr: [], stt: [] });
      c.conf = c.conf ? combine(c.conf, conf) : conf;
      c[src].push(why);
    };
    // opts.learned: 손으로 정한 점수 대신 2026 정규시즌 기록에서 배운 확률 (learned.js, 기본 꺼짐 — docs/시험/학습_결과.md)
    const lp = opts.learned && typeof Learned !== "undefined" ? Learned.probs(prev, cur) : null;
    const rules = diffRules(prev, cur, stt, opts);
    rules.map(([id, conf, why]) => (lp && id in lp ? [id, lp[id], `${why} · 기록 확률`] : [id, conf, why])).forEach(add("ocr"));
    const kw = keywordRules(stt, opts.fuzzy !== false);
    kw.forEach(add("stt"));
    for (const { id, quote } of llmIds) {
      if (!RULES[id] || kw.some(([k]) => k === id)) continue;
      add("stt")([id, 0.6, `LLM 분류 '${quote}'`]);
    }
    // 스코어보드와 모순되는 해설 후보 제거: 볼넷·사구는 반드시 '아웃 그대로 + 타자 1루 + 상태 변화'가 보여야 함
    // (해설은 "볼넷 두 개와 몸에 맞는 볼 하나"처럼 이닝 정리·기록 언급이 많음 → 공수교대·해설 전용 이벤트에서 오감지)
    if (opts.consistency !== false) {
      // 투구만 바뀐 스텝(0-0 → 3-2 등)은 타석 결과가 아님 → 카운트 초기화, 주자·점수 변화 중 하나가 있어야 함
      const result = !sameBases(prev, cur) || runs(cur) !== runs(prev) || (countReset(cur) && !countReset(prev));
      const reached = result && cur.inning === prev.inning && cur.half === prev.half && cur.outs === prev.outs && cur.bases[0] &&
        (opts.forced === false || forcedOk(prev, cur));
      for (const id of ["walk", "hbp"]) if (cand[id] && !cand[id].ocr.length && !reached) delete cand[id];
      // 삼진도 반드시 아웃이 늘거나 공수교대가 보임 ("삼진 잡기 위해서 변화구를…" 같은 언급만으로는 내지 않음)
      const outRecorded = cur.outs > prev.outs || cur.inning !== prev.inning || cur.half !== prev.half;
      // opts.sttK: 2스트라이크에서 '헛스윙 삼진' 같은 결정적인 말이면 점수판이 안 바뀌어도 인정 (R3)
      const saidK = opts.sttK && prev === cur && prev.strikes === 2 && strikeoutSaid(stt, false) > 0;
      if (cand.strikeout && !cand.strikeout.ocr.length && !outRecorded && !saidK) delete cand.strikeout;
      if (saidK && !cand.strikeout) add("stt")(["strikeout", 0.6, "결정적인 삼진 해설"]);
      // 희생번트·희생플라이·병살도 타자(주자) 아웃이 있어야 성립 (4차 시험: 다음 타자 투구 중 "번트를 성공시키는 장면" 회고 → 희생번트 중복)
      if (opts.sacOut !== false)
        for (const id of ["sac_bunt", "sac_fly", "double_play"]) if (cand[id] && !cand[id].ocr.length && !outRecorded) delete cand[id];
      // 희생번트·희생플라이는 규칙상 '2아웃 전 + 진루할 주자'가 있어야 성립 (7차 시험: 2사 주자 없는 번트 아웃,
      // '삼자범퇴'를 '3자 번트'로 받아쓴 이닝 정리가 공수교대 스텝에서 희생번트로)
      if (opts.sacPre !== false)
        for (const id of ["sac_bunt", "sac_fly"]) if (cand[id] && !cand[id].ocr.length && !(prev.outs < 2 && runnerCount(prev) > 0)) delete cand[id];
      // 폭투·도루·보크는 정의상 주자가 진루해야 성립 ("공이 뒤로 빠졌는데…"만 있고 주자 변화가 없으면 그냥 볼)
      const runnerMoved = !sameBases(prev, cur) || runs(cur) !== runs(prev);
      for (const id of ["wild_pitch", "stolen_base", "balk"]) if (cand[id] && !cand[id].ocr.length && !runnerMoved) delete cand[id];
      // 파울은 아웃·공수교대를 만들지 않음 (4차 시험: "파울 지역에서 잡아내면서 3아웃" → 공수교대가 '파울'로)
      for (const id of ["foul", "foul_two_strike"]) if (cand[id] && !cand[id].ocr.length && outRecorded) delete cand[id];
    }
    // 같은 플레이의 늦은 그래픽 갱신 (2차 시험: 밀어내기 볼넷 → 리플레이 23초 → 점수판 +1이 따로 반영되어 볼넷 두 번)
    // 직전 이벤트 직후 상태(카운트 0-0)에서 바로 이어진 변화면 같은 규칙을 다시 내지 않음
    const last = opts.last;
    // 단, 공수교대가 또 보이면 그건 다음 반 이닝 (7차 시험: 2회말 → 편집 → 3회초가 연달아 와서 두 번째 공수교대가 지워짐)
    const newHalf = cur.inning !== prev.inning || cur.half !== prev.half;
    if (opts.dedup !== false && last && cand[last.type] && countReset(prev) && JSON.stringify(prev) === JSON.stringify(last.state) && !(last.type === "inning_end" && newHalf))
      delete cand[last.type];
    // 이미 다른 근거(끊긴 화면 R1, K 그래픽 R2, 해설 R3)로 낸 삼진을 같은 타석에서 다시 내지 않음
    if (opts.noStrikeout) delete cand.strikeout;
    if (last && last.sttOnly && last.type === "strikeout" && cand.strikeout && JSON.stringify(prev) === JSON.stringify(last.state)) delete cand.strikeout;
    // 반대 근거: 스코어보드 모양만으로 나온 후보인데 해설이 다른 플레이를 말하면 낮춤
    // (정확한 일치만 사용 — 발음 유사까지 쓰면 반대 근거 자체가 오탐이 됨)
    if (opts.against !== false && stt) {
      for (const c of Object.values(cand)) {
        const neg = (RULES[c.type].against || []).find((w) => stt.includes(w));
        if (neg && !c.stt.length) {
          c.conf *= 0.6;
          c.against = neg;
        }
      }
    }
    // opts.lr: 점수판 확률 × 해설 우도비 (베이즈, docs/시험/결합_계획.md). 점수판 후보가 있는 6종만, 옛 결합값을 대체
    if (lp && opts.lr) {
      const ev = (id) => {
        const k = kw.find(([x]) => x === id);
        if (k) return k[1] >= 0.6 ? "exact" : "fuzzy";
        if (llmIds.some((x) => x.id === id)) return "fuzzy"; // LLM 분류는 세어 본 자료가 없어 약한 근거로 봄
        return stt && (RULES[id].against || []).some((w) => stt.includes(w)) ? "against" : "none";
      };
      const w = Object.fromEntries(Learned.SIX.map((id) => [id, lp[id] * opts.lr[ev(id)]]));
      const z = 1 - Learned.SIX.reduce((a, id) => a + lp[id], 0) + Object.values(w).reduce((a, b) => a + b, 0);
      for (const id of Learned.SIX) if (cand[id] && cand[id].ocr.length) Object.assign(cand[id], { conf: w[id] / z, ev: ev(id), prior: lp[id] });
    }
    // 공수교대는 다른 규칙과 겹치면 보조 정보로 밀어냄
    const rank = (c) => c.conf - (c.type === "inning_end" ? 0.1 : 0);
    return Object.values(cand).sort((a, b) => rank(b) - rank(a));
  }

  // 화면으로는 확인할 수 없는(카운트·규정으로 정해지는) 이벤트는 VLM을 부르지 않음
  // 실제 중계 테스트에서 볼넷·공수교대 장면은 VLM이 항상 '없음'이라 답해 비용만 들었음
  const NO_VLM = new Set(["walk", "pitch_clock", "abs", "inning_end", "foul", "foul_two_strike", "strikeout"]);
  const needsVlm = (top) => !!top && !NO_VLM.has(top.type) && top.conf >= 0.4 && top.conf < VLM_THRESHOLD;

  /**
   * 2단계: (VLM 결과 반영 후) 최종 이벤트 결정
   * VLM 정책 (held-out 결과 반영): 7B VLM은 후보를 주면 '예'라고 답하는 편향이 커서
   *  - '아니다'는 항상 반영 (신뢰도 × 0.8)
   *  - '맞다'는 해설 근거도 있는 후보일 때만 신뢰도를 올림 (스코어보드 추정 + VLM 둘만으로는 확정하지 않음)
   */
  function finalize(sorted, frame, vlmCalled, opts = {}) {
    const top = sorted[0];
    // opts.tau: 기록 확률을 쓴 스코어보드 후보 6종만 다른 표시 기준 (실험용)
    const need = opts.learned && opts.tau && top && top.ocr.length && Learned.SIX.includes(top.type) ? opts.tau : SHOW_THRESHOLD;
    let vlm = { called: false };
    if (vlmCalled) {
      const confirmed = !!(frame && frame.confirms.includes(top.type));
      vlm = { called: true, desc: frame ? frame.desc : "확인할 장면 없음 (판단 보류)", confirmed };
      if (confirmed && top.stt.length) top.conf = combine(top.conf, 0.75);
      else if (confirmed) vlm.note = "해설 근거가 없어 VLM 확인만으로는 올리지 않음";
      else if (frame) top.conf *= 0.8;
    }
    if (!top || top.conf < need) return { event: null, candidates: sorted, vlm };
    const related = sorted.slice(1).filter((c) => c.conf >= 0.5).map((c) => c.type).slice(0, 2);
    // 3아웃째 플레이(삼진 등)와 공수교대가 한 스텝에 같이 보이면 공수교대도 따로 알림
    // (4차 시험: 이닝 끝 삼진 → 화면 전환 → 다음 이닝 스코어보드. 자막이 '삼진' 하나뿐이라 공수교대를 놓침)
    const inn = sorted.find((c) => c.type === "inning_end" && c.ocr.length && c.conf >= SHOW_THRESHOLD);
    const also = inn && top.type !== "inning_end" ? ["inning_end"] : [];
    return { event: { ...top, related: related.filter((id) => !also.includes(id)), also }, candidates: sorted, vlm };
  }

  /** 동기 감지 — VLM 결과(frame)를 이미 갖고 있을 때 (데모 피드, 되감기 재생) */
  function detect(prev, cur, stt = "", frame = null, allowVlm = true, opts = {}) {
    const sorted = score(prev, cur, stt, [], opts);
    return finalize(sorted, frame, allowVlm && needsVlm(sorted[0]), opts);
  }

  /**
   * 비동기 감지
   *  - classifyFn(stt): LLM 해설 분류기 (해설이 있을 때)
   *  - vlmFn(후보들): 애매할 때만 키프레임 확인 (없으면 VLM 생략)
   */
  async function detectAsync(prev, cur, stt, vlmFn, classifyFn, opts = {}) {
    let llmIds = [];
    if (classifyFn && stt && stt.trim()) {
      try {
        llmIds = (await classifyFn(stt)) || [];
      } catch (e) {
        console.warn("해설 분류 실패", e);
      }
    }
    const sorted = score(prev, cur, stt, llmIds, opts);
    if (!vlmFn || !needsVlm(sorted[0])) return finalize(sorted, null, false, opts);
    const cands = sorted.filter((c) => c.conf >= 0.3).slice(0, 3);
    let frame = null;
    try {
      frame = await vlmFn(cands);
    } catch (e) {
      console.warn("VLM 실패", e);
    }
    // VLM이 1순위가 아닌 다른 후보를 확인했다면, 해설 근거도 있는 후보일 때만 맨 앞으로
    if (frame && frame.confirms.length && frame.confirms[0] !== sorted[0].type) {
      const i = sorted.findIndex((c) => c.type === frame.confirms[0]);
      if (i > 0 && sorted[i].stt.length) sorted.unshift(sorted.splice(i, 1)[0]);
    }
    return finalize(sorted, frame, true, opts);
  }

  /** 예고 자막: 현재 상태만으로 판단 (영상 분석 불필요) */
  function predict(s) {
    if (s.outs >= 3) return null;
    const [b1, b2, b3] = s.bases;
    if (s.outs < 2 && b1 && b2) return "infield_fly";
    if (s.strikes === 2 && (!b1 || s.outs === 2)) return "dropped_third_strike";
    if (s.outs < 2 && b3) return "tag_up";
    if (b1 && b2 && b3) return "force_out";
    if (s.balls === 3) return "walk";
    if (s.strikes === 2) return "foul_two_strike";
    return null;
  }

  /** 해설 문장에 규칙 키워드가 있는지 (스코어보드 변화 없는 이벤트용) */
  const hasRuleKeyword = (text) => keywordRules(text).length > 0;

  return { detect, detectAsync, predict, hasRuleKeyword, strikeoutSaid, score, jamo, fuzzyHit, SHOW_THRESHOLD };
})();

const Captioner = (() => {
  const halfText = (s) => `${s.inning}회${s.half === "top" ? "초" : "말"}`;
  const stateText = (s) =>
    `${halfText(s)} ${s.outs}아웃, ${s.balls}볼 ${s.strikes}스트라이크, ${basesText(s)}, ` +
    `점수 ${s.teams.away} ${s.score.away} : ${s.score.home} ${s.teams.home}`;

  /** 실서비스에서 LLM에 보낼 프롬프트 (화면에서 미리보기 제공) */
  function buildPrompt(event, s, prev, level, stt) {
    const r = RULES[event.type];
    return [
      "[SYSTEM] 너는 야구 중계 자막 해설가다. 시청자 수준에 맞춰 40자 이내의 한 줄 자막과 2문장 이내의 상세 설명을 JSON으로 출력하라. 제공된 규칙 외의 내용은 지어내지 마라.",
      `[수준] ${level === "beginner" ? "입문자" : "중급자"}`,
      `[직전 상태] ${prev ? stateText(prev) : "-"}`,
      `[현재 상태] ${stateText(s)}`,
      `[해설 STT] "${stt}"`,
      `[감지 이벤트] ${r.name} (신뢰도 ${(event.conf * 100).toFixed(0)}%)`,
      `[검색된 규칙] ${r.ref} — ${r.intermediate.detail}`,
      '[출력 형식] {"subtitle": "...", "detail": "...", "rule_ref": "..."}',
    ].join("\n");
  }

  /**
   * 자막 생성.
   * TODO(LLM 연동): 백엔드 /api/caption 에 buildPrompt() 결과를 보내고 응답 JSON을 사용.
   *                 지금은 룰카드 템플릿으로 대체(=LLM 실패 시 폴백 경로와 동일).
   */
  function generate(event, s, prev, level) {
    const r = RULES[event.type];
    const L = r[level] || r.beginner;
    return {
      ruleId: event.type,
      title: r.name,
      // 입문: 점수판 사실로 만든 장면 설명이 있으면 그것을 (explain.js)
      text: (level === "beginner" && typeof Explain !== "undefined" && Explain.caption(event.type, s, prev)) ||
        (typeof L.caption === "function" ? L.caption(s, prev) : L.caption),
      detail: L.detail,
      ref: r.ref,
      related: event.related.map((id) => ({ id, name: RULES[id].name })),
    };
  }

  return { generate, buildPrompt, stateText, halfText };
})();
