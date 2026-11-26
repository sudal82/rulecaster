/**
 * 해설 우선 상황 인지 — 해설 문장만 듣고 '지금 막 일어난 상황'을 알아챔 (점수판 없이도 동작)
 *
 *   const c = Commentary.create();
 *   c.hear({ start, end, text }) → { type, t, quote, conf } | null
 *
 * 원칙
 *  - 해설가가 결과를 말하는 꼴("볼넷입니다", "헛스윙 삼진", "담장 넘어갑니다")만 인정
 *  - 기록·회고·가정 문장("삼진 두 개", "지난 타석 안타", "~라면", "잡기 위해서")은 버림
 *  - 같은 상황은 SAME초 안에 다시 내지 않음 (해설은 결과를 여러 번 되풀이해 말함)
 *  - 설명은 공식 용어 카드(rules.js + official.js)로만
 */
const Commentary = (() => {
  const SAME = 22; // (연달아 나올 수 있는 볼넷·삼진·사구·안타는 SAME_OFTEN)
  const SAME_LONG = 75; // 홈런은 회고를 오래 함
  const SAME_OFTEN = 13; // 같은 상황을 다시 내지 않는 시간
  const GAP = 5; // 다른 상황이라도 이보다 붙어 나오면 더 확실한 것 하나만

  /** 음성 인식이 자주 틀리는 야구 낱말 (12구간에서 본 것) */
  const FIX = [
    [/헛\s?소잉|헛\s?수잉|헛\s?수인|헛\s?소임|허\s?스윙|호수행/g, "헛스윙"],
    [/슝\s?삼진|스윙\s?상진|스윙\s?섬진|스윙\s?선진/g, "스윙 삼진"],
    [/세인\s?섬진|서서?\s?윈\s?섬진|수인\s?섬진/g, "스윙 삼진"],
    [/[3삼]\s?(진|전|제|섬진)(?![가-힣]*루)/g, "삼진"],
    [/섬진|선진|상진/g, "삼진"],
    [/(생|셍|헛)\s?삼진/g, "헛스윙 삼진"],
    [/(평|병|정)\s?(설|살)\s?(타|탕)/g, "병살타"],
    [/삼진\s?암/g, "삼진 아웃"],
    [/볼\s?(넛|렛|런|른|란|르십|러시|러 시)/g, "볼넷"],
    [/보\s?(울|을)\s?렛|벌\s?렛/g, "볼넷"],
    [/(몸|못)\s?맞는/g, "몸에 맞는"],
    [/4-4-9|4\s?4\s?9|사사구/g, "사사구"],
    [/희색\s?번트/g, "희생번트"],
    [/(3|세|새|선|삼)\s?(자|타자)\s?범\s?(퇴|패|때|테|투)/g, "삼자범퇴"],
    [/포볼/g, "볼넷"],
    [/한타|안탈|한\s?차(?=\s|[.,]|박|입)/g, "안타"],
    [/호런|호노|홈런드|훈련과/g, "홈런"],
    [/희생\s?범|번틀|원투를 됐|번트를? (됐|뗐|댔)/g, (m) => (m.includes("희생") ? "희생번트" : "번트를 댔")],
    [/땅벌|땅불|땅\s?볼/g, "땅볼"],
    [/뜬\s?거\b|뜬\s?공/g, "뜬공"],
    [/아우십니다|아웃십니다/g, "아웃입니다"],
    [/일로(?=\s|[.,에서])/g, "1루"],
    [/실착|실적(?= 오히려)/g, "실책"],
  ];
  const clean = (t) => FIX.reduce((s, [re, to]) => s.replace(re, to), t);

  /** 지금 상황이 아닌 말: 기록·회고·가정·의도 */
  const NOT_NOW = /(이|가)?\s?아니(다|라|고|지만|에요)|오히려[^.!?]{0,4}(더블|병살)|많아지|중요한 변수|\d+\s?개\s?(의\s?)?(탈\s?)?삼진|것 같아요$|처럼|진배\s?없|다름\s?없|마찬가지|속에서도?\s|줄 알았|치는 선수들/.source + "|" + /(지난|어제|앞선|전날|첫 타석|두 번째 타석|세 번째 타석|시즌|통산|평균|기록|역대|이번 시리즈|1차전|2차전|3차전|4차전|5차전)[^.!?]{0,18}(삼진|볼넷|안타|홈런|도루|실책|병살|번트)|(삼진|볼넷|안타|홈런|도루|실책|병살|번트|땅볼|뜬공)[^.!?]{0,6}(\d+|한|두|세|네|다섯)\s?(개|번|차례)|(삼진|볼넷|안타|홈런|도루|실책|병살|번트)[^.!?]{0,4}(나왔던|있었던|했던|쳤던|당했던|나온 이번)|(삼진|볼넷|안타|홈런|병살|번트|도루|땅볼|뜬공)[^.!?]{0,12}(위해|위한|노리|노려|기대|필요|생각|라면|으면|면은|거든|잖아|지 않|않았|못 하|안 나|나와야|쳐야|잡아야|도 쉽지|사인|자세|같은 경우|한다면|경우에)/.source;
  const NOT_NOW_RE = new RegExp(NOT_NOW);

  // [종류, 결과를 말하는 꼴, 확실함]. 위에 있을수록 먼저
  const P = [
    ["video_review", /비디오\s?판독/, 0.9],
    ["infield_fly", /인필드\s?플라이/, 0.95],
    ["balk", /보크(입니다|를|가|로|!|\.)/, 0.9],
    ["dropped_third_strike", /낫\s?아웃/, 0.9],
    ["hbp", /몸에\s?맞(는|았|고|으|습)|몸\s?맞는|맞는 (볼|공)|(팔|다리|등|어깨|엉덩이|손|발|옆구리|무릎|허벅지|유니폼)(에|쪽에?|를)?\s?맞았|데드볼|초구에? 맞|사구(입니다|로)/, 0.9],
    ["home_run", /홈런|(담장|펜스|폴대|관중석|왼쪽|오른쪽|좌측|우측|가운데|중앙)[^.!?]{0,8}넘(어갑|어갔|겼|깁|습|었)|^넘어갑니다|^넘어갔습니다|투런포|쓰리런|스리런|솔로포|그랜드\s?슬램|만루포/, 0.9],
    ["double_play", /병살|더블\s?플레이|더블\s?아웃|아웃\s?카운트 (두|2)\s?개를 한/, 0.8],
    ["sac_fly", /희생\s?플라이|(잡았고|잡은 뒤|잡아냈고)[^.!?]{0,8}3루\s?주자[^.!?]{0,10}(홈|득점|들어)/, 0.95],
    ["sac_bunt", /희생\s?번트|번트\s?성공|번트를 댔|번트 댔|보내기 번트/, 0.85],
    ["stolen_base", /도루\s?(성공|입니다|까지|에 성공|를 성공)|2루\s?도루|3루\s?도루|베이스를 훔|도루해/, 0.85],
    ["wild_pitch", /폭투|와일드\s?피치|패스트볼이? (나|로)|공이?\s?뒤로 빠|뒤로 빠졌|뒤쪽으로 빠(졌|뜨|트|집|지)|포수 뒤로/, 0.85],
    ["strikeout", /(헛?스윙|루킹|[삼3]구|탈)\s?삼진|삼진(입니다|으로|\s?아웃|\s?처리|!|\.|$)|스트라이크\s?아웃|연속\s?삼진|째 삼진|삼진(을|도)?\s?(잡아|뽑아|당)/, 0.9],
    ["walk", /고의\s?(4|사)구|자동\s?(고의)?(4|사)구|1루를\s?채(우는군|웁니다|웠습니다|우네요)|거릅니다|걸러\s?보냅|밀어내기\s?볼넷|스트레이트\s?볼넷|볼넷(입니다|으로|이|을|\s?출루|!|\.|$)|걸어\s?나갑|볼넷을? (내|얻|골)|고의\s?(4구|사구)/, 0.85],
    ["tag_up", /태그\s?업|리터치|언더\s?베이스|주자는?\s?태그[^.!?]{0,12}(까지|갑니다|뜁)/, 0.85],
    ["force_out", /포스\s?아웃|선행\s?주자\s?(를\s?)?(아웃|잡)|주자만\s?바(뀌|뀝|뀐)|2루에서\s?(먼저\s?)?아웃/, 0.75],
    ["error", /처리하지 못했|(글러브|글로브)[^.!?]{0,6}맞고[^.!?]{0,6}떨어|실책|에러|악송구|송구가\s?(빠|벗어)|놓(쳤|칩|치고|치는)|글러브에서 빠|뒤로 빠트|공을\s?흘/, 0.75],
    ["inning_end", /이닝\s?(종료|끝|마무리|을 마)|쓰리\s?아웃|3\s?아웃|삼자\s?범퇴|공수\s?교대|(초|말|이닝|회)(은|는|을|를)? (이렇게 )?마무리/, 0.8],
    ["hit", /(적시|결승|동점|역전|선제)\s?타|2루타|3루타|안타(입니다|로|!|\.|를 (쳐|때|뽑|만)|가 (됐|되|나|됩)|\s?출루|\s?연결|$)|(앞|옆|사이|오중간|좌중간|우중간|왼쪽|오른쪽|중견수|좌익수|우익수)[^.!?]{0,8}(떨어집|떨어지는|떨어졌|빠져나|빠집|가릅|가르는|갈랐|뚫)|유격수 옆을 뺍|사이를 (뺍|빠|뚫)/, 0.8],
    ["ground_out", /땅볼[^.!?]{0,14}(아웃|처리|1루|잡|던)|1루에서\s?(아웃|처리|잡)|1루(로|에)\s?(던|송구|뿌)[^.!?]{0,10}(아웃|잡|처리)|땅볼\s?아웃|땅볼(입니다|\.|!|$)/, 0.75],
    ["fly_out", /(중견수|좌익수|우익수|유격수|1루수|2루수|3루수|포수|야수|외야수)[^.!?]{0,14}(잡습|잡아냅|잡았|잡아내|처리|잡힙|잡혔)|뜬공[^.!?]{0,8}(아웃|처리|잡|물러)|플라이\s?아웃|(높게|높이)\s?떴|떴습니다|뜬공(입니다|\.|!|$)|직선타|라인\s?드라이브[^.!?]{0,8}(잡|아웃)/, 0.7],
  ];

  /* 발음이 비슷한 결과 표현 — 음성 인식이 낱말을 틀려도 '결과를 말하는 꼴' 전체가 비슷하면 인정 (자모 편집 거리) */
  const SOUND = [
    ["walk", ["볼넷입니다", "볼넷으로", "볼넷을 얻어"], 0.72],
    ["strikeout", ["헛스윙 삼진", "루킹 삼진", "삼구 삼진", "삼진 아웃"], 0.75],
    ["hbp", ["몸에 맞는 볼", "몸에 맞았습니다"], 0.74],
    ["double_play", ["병살타입니다", "더블 플레이"], 0.78],
    ["infield_fly", ["인필드 플라이"], 0.74],
    ["sac_fly", ["희생플라이"], 0.76],
    ["sac_bunt", ["희생번트", "번트를 댔습니다", "번트 성공"], 0.76],
    ["home_run", ["홈런입니다", "담장을 넘어갑니다", "담장 넘어갑니다"], 0.76],
  ];
  const CHO = (c) => {
    const x = c.charCodeAt(0) - 0xac00;
    return x < 0 || x >= 11172 ? "" : String.fromCharCode(0x1100 + Math.floor(x / 588), 0x1161 + Math.floor((x % 588) / 28)) + (x % 28 ? String.fromCharCode(0x11a7 + (x % 28)) : "");
  };
  const jamo = (t) => [...t.replace(/\d/g, (d) => "영일이삼사오육칠팔구"[d])].map(CHO).join("");
  function near(k, t) {
    let prev = Array(t.length + 1).fill(0);
    for (let i = 1; i <= k.length; i++) {
      const cur = [i];
      for (let j = 1; j <= t.length; j++) cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (k[i - 1] === t[j - 1] ? 0 : 1));
      prev = cur;
    }
    return 1 - Math.min(...prev) / k.length;
  }
  const SOUND_J = SOUND.map(([type, ks, need]) => [type, ks.map((k) => [k, jamo(k)]), need]);
  function bySound(s) {
    const j = jamo(s);
    if (j.length < 8) return null;
    let best = null;
    for (const [type, ks, need] of SOUND_J)
      for (const [k, kj] of ks) {
        const v = near(kj, j);
        if (v >= need && (!best || v > best.v)) best = { type, v, word: k };
      }
    return best;
  }

  /** 한 문장에서 상황 하나 (가장 확실한 것) */
  function detect(raw, sound = true) {
    const text = clean(raw);
    let best = null;
    for (const s of text.split(/(?<=[.!?])\s+/)) {
      if (NOT_NOW_RE.test(s)) continue;
      for (const [type, re, conf] of P) {
        const m = re.exec(s);
        if (m && (!best || conf > best.conf)) {
          best = { type, conf, quote: s.trim().slice(0, 60), word: m[0] };
        }
      }
      // 볼 판정·페어·파울을 말한 문장은 발음 비교 안 함 ("페어볼입니다" ≠ "볼넷입니다")
      if (!best && sound && !/페어|파울|볼입니다|볼이에요|볼\s?카운트/.test(s)) {
        const b = bySound(s);
        if (b) best = { type: b.type, conf: 0.7, quote: s.trim().slice(0, 60), word: null, like: b.word };
      }
    }
    return best;
  }

  /** 함께 나와도 되는 것: 이닝 끝은 앞 상황의 결과라 따로 보여 줌 */
  const FOLLOWS = { inning_end: ["strikeout", "ground_out", "fly_out", "double_play", "force_out"] };
  /** 같은 플레이를 다르게 부르는 것 — 먼저 나온 구체적인 것만 */
  const SAME_PLAY = [["hit", "error"], ["ground_out", "double_play", "force_out"], ["fly_out", "sac_fly", "tag_up", "infield_fly"], ["home_run", "hit"], ["sac_bunt", "ground_out"], ["walk", "hbp"], ["strikeout", "dropped_third_strike"], ["hit", "ground_out"], ["hit", "fly_out"], ["home_run", "fly_out"]];

  /** 말끝에서 나누기 — 받아쓰기가 마침표를 안 찍어도 '지금 상황'과 '기록·회고'가 한 덩어리로 섞이지 않게 (tools/train_commentary.py와 같은 규칙) */
  const END = /(?<=(?:니다|어요|아요|해요|예요|에요|네요|데요|거든요|까요|고요|세요|군요|지요|죠|[.!?]))\s+/;
  function clauses(seg) {
    const parts = [];
    for (const p of seg.text.trim().split(END)) {
      if (parts.length && parts[parts.length - 1].length < 5) parts[parts.length - 1] += " " + p;
      else if (p) parts.push(p);
    }
    const total = parts.reduce((a, p) => a + p.length, 0) || 1, dur = Math.max(0, (seg.end ?? seg.start) - seg.start);
    let done = 0;
    return parts.map((text) => {
      const start = seg.start + (dur * done) / total;
      done += text.length;
      return { ...seg, text, start, end: seg.start + (dur * done) / total };
    });
  }

  function create(opts = {}) {
    let log = [];
    return {
      reset: () => (log = []),
      /** 다른 곳(점수판 그래픽)에서 이미 알아챈 상황을 알려 줌 — 해설이 같은 말을 해도 되풀이하지 않게 */
      note: (type, t) => log.push({ type, t }),
      /** 한 덩어리를 말끝에서 나눠 차례로 듣고, 처음 알아챈 상황들을 돌려줌 */
      hearAll(seg) {
        const cs = clauses(seg), ds = cs.map((c) => detect(c.text, opts.sound !== false));
        // 같은 덩어리 안에서 같은 플레이를 더 구체적으로 말하면 (땅볼 … 병살타입니다) 앞의 것은 건너뜀
        const weaker = (i) => ds[i] && ds.some((d, j) => j > i && d && d.type !== ds[i].type && d.conf > ds[i].conf && SAME_PLAY.some((g) => g.includes(d.type) && g.includes(ds[i].type)));
        return cs.map((c, i) => (weaker(i) ? null : this.hear(c))).filter(Boolean);
      },
      hear(seg) {
        let d = detect(seg.text, opts.sound !== false);
        const t = seg.start;
        // 규칙이 못 찾은 문장만 학습한 분류기로 (앞 12초 안에 규칙이 낸 것이 없을 때)
        if (d && opts.possible && !opts.possible(d.type, t)) d = null;
        if (!d && opts.ml !== false && !NOT_NOW_RE.test(seg.text) && typeof CommentaryML !== "undefined" && !log.some((e) => t - e.t < 12)) {
          const m = CommentaryML.detect(seg.text, opts.tau);
          if (m && (!opts.possible || opts.possible(m.type, t))) d = { type: m.type, conf: m.p, quote: seg.text.trim().slice(0, 60), word: null, ml: true };
        }
        if (!d) return null;
        const recent = log.filter((e) => t - e.t < (d.type === "home_run" ? SAME_LONG : ["walk", "strikeout", "hbp", "hit"].includes(d.type) ? SAME_OFTEN : SAME));
        if (recent.some((e) => e.type === d.type)) return null;
        const last = log[log.length - 1];
        if (last && t - last.t < (last.type === "walk" && d.type === "hbp" ? 6 : 12) && SAME_PLAY.some((g) => g.includes(last.type) && g.includes(d.type) && g[0] !== g[1])) return null;
        if (last && t - last.t < GAP && !(FOLLOWS[d.type] || []).includes(last.type)) return null;
        const ev = { ...d, t };
        log.push(ev);
        return ev;
      },
    };
  }
  return { create, detect, clean, clauses };
})();
