/**
 * 해설에서 들은 경기 상황(아웃·주자·볼카운트)을 기억하고, 상황별 한 줄 설명을 만듦 (점수판 없이)
 */
const Situation = (() => {
  const OUT = [[/무사(?!말)|노\s?아웃/, 0], [/원\s?아웃|1\s?사(?!구)|일사(?!구)|1\s?아웃/, 1], [/투\s?아웃|2\s?사(?!구)|이사(?!구|를|가)|2\s?아웃|투아우/, 2]];
  const NUM = { 원: 1, 투: 2, 쓰리: 3, 스리: 3, 노: 0, 1: 1, 2: 2, 3: 3, 0: 0 };

  function create() {
    let s = {};
    return {
      get: () => s,
      reset: () => (s = {}),
      hear(text) {
        for (const [re, n] of OUT) if (re.test(text)) s.outs = n;
        // 결과를 말하는 문장 속 주자("만루 홈런", "3루 주자 홈으로")는 지금 상황이 아님 (반복학습 11회)
        // 문장마다 따져서, 결과를 말하지 않는 문장만 씀 ("무사 주자 3루. 외야로 큰 타구… 홈으로!")
        const calm = text.split(/(?<=[.!?])\s+/).filter((x) => !/홈런|홈으로|홈인|득점|들어옵|들어왔|밟습|홍락|넘어갑|(가|이|로)\s?(됩니다|됐습니다|되었습니다|되네요|만들어|채워)/.test(x)).join(" ");
        const result = !calm;
        text = calm || text;
        if (result) {
          // 주자는 건너뜀
        } else if (/만루|모든 베이스/.test(text)) s.bases = "만루";
        else if (/(주자|자자)[^.]{0,6}1\s?[,·\s]\s?2루|1\s?[,·]\s?2루|1루와 2루|2루와 1루|1루\s?2루\s?주자|2루\s?1루\s?주자/.test(text)) s.bases = "주자 1·2루";
        else if (/1\s?[,·]\s?3루|1루와 3루|3루와 1루|양\s?코너/.test(text)) s.bases = "주자 1·3루";
        else if (/2\s?[,·]\s?3루|2루와 3루|3루와 2루|3루\s?주자\s?2루\s?주자|2루\s?주자\s?3루\s?주자/.test(text)) s.bases = "주자 2·3루";
        else if (/주자\s?(는\s?)?([123])루|([123])루\s?주자|([무원투12])\s?(사|아웃)\s?(에\s?)?(주자\s?)?([123])루/.test(text)) {
          const m = text.match(/([123])루/);
          if (m) s.bases = `주자 ${m[1]}루`;
        } else if (/주자\s?(는\s?)?없|주자 없는/.test(text)) s.bases = "주자 없음";
        if (/풀\s?카운트/.test(text)) s.count = "3볼 2스트라이크";
        const c = text.match(/(노|원|투|쓰리|스리|[0-3])\s?볼\s?(노|원|투|[0-2])\s?스트라이크/) || text.match(/(노|원|투|쓰리|스리) 앤 (노|원|투)/);
        // "원투에서 스윙 삼진"처럼 숫자 둘 + '에서'도 볼카운트 (볼이 먼저)
        const c2 = !c && text.match(/(노|원|투|쓰리|스리)\s?(노|원|투)(에서|\s카운트)/);
        if (c || c2) { const m = c || c2; s.count = `${NUM[m[1]]}볼 ${NUM[m[2]]}스트라이크`; }
        return s;
      },
      /** 점수판을 읽었으면 그것이 정확함 */
      board(st) {
        s = { outs: st.outs, bases: basesText(st), count: `${st.balls}볼 ${st.strikes}스트라이크` };
      },
      /** 상황이 일어난 뒤 달라지는 것 */
      after(type) {
        s.count = undefined;
        const out = ["strikeout", "ground_out", "fly_out", "field_out", "sac_bunt", "sac_fly", "force_out", "infield_fly"].includes(type) ? 1 : type === "double_play" ? 2 : 0;
        if (out && s.outs != null) s.outs = s.outs + out >= 3 ? undefined : s.outs + out;
        if (type === "home_run") s.bases = "주자 없음";
        // 볼넷·사구: 1루부터 밀려 있는 주자만 한 베이스씩 (규칙대로 계산할 수 있는 것만)
        else if ((type === "walk" || type === "hbp") && BASES[s.bases]) {
          const [a, b, c] = BASES[s.bases], nb = [1, a ? 1 : b, a && b ? 1 : c];
          s.bases = Object.keys(BASES).find((k) => BASES[k].join() === nb.join());
        } else if (!["strikeout", "foul", "foul_two_strike", "pitch_clock", "abs", "video_review", "inning_end"].includes(type)) s.bases = undefined; // 타구 뒤 주자는 알 수 없음
        if (type === "inning_end") s = {};
      },
      text: () => [s.outs != null ? ["무사", "1사", "2사"][s.outs] : null, s.bases, s.count].filter(Boolean).join(" · "),
    };
  }

  const LINE = {
    strikeout: "세 번째 스트라이크! 타자는 삼진(스트라이크 아웃)으로 물러나요.",
    walk: "볼 4개로 볼넷! 타자는 아웃될 염려 없이 1루로 나가요.",
    hbp: "투구에 맞아 사구! 타자는 1루로 나가고, 자리를 비워 줘야 하는 주자는 진루해요.",
    hit: "안타! 야수가 처리하지 못해 타자가 안전하게 베이스에 나갔어요.",
    home_run: "홈런! 타구가 펜스를 넘어 타자와 나가 있던 주자가 모두 득점해요.",
    ground_out: "땅볼 아웃! 타자가 1루에 닿기 전에 공을 잡은 야수가 1루에 태그했어요.",
    fly_out: "플라이 아웃! 땅에 닿기 전에 타구를 잡으면 타자는 아웃이에요.",
    field_out: "타구 아웃! 플라이 볼이 잡혔거나 1루에 닿기 전에 태그됐어요.",
    double_play: "더블 플레이(병살)! 연결된 동작으로 두 명을 아웃시켰어요.",
    sac_bunt: "희생번트! 타자는 아웃되고 주자를 다음 베이스로 보냈어요.",
    sac_fly: "희생플라이! 플라이 볼이 잡힌 뒤 주자가 홈에 들어왔어요.",
    stolen_base: "도루! 주자가 안타나 실책의 도움 없이 다음 베이스로 갔어요.",
    wild_pitch: "폭투! 포수가 보통 수비로 처리할 수 없는 투구라 주자가 진루해요.",
    dropped_third_strike: "낫아웃! 포수가 제3스트라이크를 잡지 못해 타자가 1루로 뛸 수 있어요.",
    infield_fly: "인필드 플라이! 선고되는 순간 타자는 아웃이에요.",
    balk: "보크! 투수의 반칙투구행위로 모든 주자가 한 베이스씩 진루해요.",
    tag_up: "태그 업(리터치)! 플라이 볼이 잡힌 뒤 주자가 베이스를 밟고 출발했어요.",
    force_out: "포스 아웃! 꼭 진루해야 하는 주자보다 먼저 그 베이스에 태그했어요.",
    error: "실책! 처리할 수 있는 공을 놓치거나 잘못 던져 주자가 살았어요.",
    inning_end: "3아웃으로 공수교대! 공격과 수비가 바뀌어요.",
    video_review: "비디오 판독! 판정을 영상으로 다시 확인해요. 구단당 2번 신청할 수 있어요.",
    foul: "파울 볼! 2스트라이크 전이면 스트라이크로 세어요.",
    foul_two_strike: "2스트라이크 뒤의 파울 볼은 스트라이크로 세지 않아요.",
    pitch_clock: "피치클락 위반! 투수·포수가 위반하면 볼, 타자가 위반하면 스트라이크예요.",
    abs: "자동 투구 판정 시스템(ABS)이 볼과 스트라이크를 판정해요.",
  };
  /** 들은 상황을 이용한 덧붙임 */
  function extra(type, s) {
    if (type === "walk" || type === "hbp") {
      if (s.bases === "만루") return "만루라서 3루 주자가 밀려 들어와 1점이 나요(밀어내기).";
      if (s.bases === "주자 1루") return "1루 주자는 자리를 비워 줘야 해서 2루로 가요.";
      if (s.bases === "주자 1·2루") return "1·2루 주자가 한 베이스씩 밀려 만루가 돼요.";
      if (s.bases === "주자 2루" || s.bases === "주자 3루") return "1루가 비어 있어 주자는 그대로예요.";
    }
    if (type === "strikeout" && s.outs === 2) return "2사였으니 3아웃, 이닝이 끝나요.";
    if (type === "sac_bunt" && s.outs === 2) return "";
    if (type === "infield_fly") return s.bases ? `${s.outs === 1 ? "1사" : "무사"} ${s.bases} 상황이라 조건에 맞아요.` : "";
    if (type === "home_run" && s.bases) return { 만루: "만루 홈런이라 4점이에요.", "주자 없음": "주자가 없어 1점이에요.", "주자 1루": "주자 한 명과 함께 2점이에요.", "주자 2루": "주자 한 명과 함께 2점이에요.", "주자 3루": "주자 한 명과 함께 2점이에요.", "주자 1·2루": "주자 두 명과 함께 3점이에요.", "주자 1·3루": "주자 두 명과 함께 3점이에요.", "주자 2·3루": "주자 두 명과 함께 3점이에요." }[s.bases] || "";
    if (type === "double_play" && s.bases === "주자 1루") return "1루 주자가 2루로 꼭 가야 해서, 2루와 1루에서 차례로 아웃시킬 수 있어요.";
    return "";
  }
  /* ---------- 지금 상황 설명 (반복학습 11회) ----------
     상황(아웃·주자·볼카운트)마다 '다음에 무엇이 일어날 수 있고 왜 그런지'. 각 줄에 근거 카드(rules.js)를 붙임 */
  const BASES = { "주자 없음": [0, 0, 0], "주자 1루": [1, 0, 0], "주자 2루": [0, 1, 0], "주자 3루": [0, 0, 1], "주자 1·2루": [1, 1, 0], "주자 1·3루": [1, 0, 1], "주자 2·3루": [0, 1, 1], 만루: [1, 1, 1] };
  function explain(s) {
    // [우선순위, 문장, 근거 카드] — 작은 수가 먼저, 최대 3줄
    const items = [], add = (pri, text, card) => items.push({ pri, text, card });
    const m = (s.count || "").match(/(\d)볼 (\d)스트라이크/), b = m ? +m[1] : null, k = m ? +m[2] : null;
    const base = BASES[s.bases], outs = s.outs, full = base && base[0] && base[1] && base[2];
    let name = "";
    if (b === 3 && k === 2) {
      name = "풀카운트";
      add(1, "풀카운트(3볼 2스트라이크): 다음 공이 볼이면 볼넷, 스트라이크면 삼진이에요. 파울이면 카운트는 그대로예요.", "walk");
    } else if (b === 3) {
      name = "3볼";
      add(1, `${b}볼 ${k}스트라이크: 볼 하나만 더 나오면 볼넷으로 타자가 1루에 나가요.`, "walk");
    } else if (k === 2) {
      name = "2스트라이크";
      add(1, `${b}볼 2스트라이크: 스트라이크 하나면 삼진이에요. 파울은 카운트가 그대로지만, 번트가 파울이 되면 삼진이에요.`, "foul_two_strike");
    }
    if (full) add(2, "만루: 타자가 주자가 되면 모든 주자가 다음 베이스로 가야 해요(포스 상태). 그래서 볼넷이나 몸에 맞는 공이면 3루 주자가 밀려 들어와 1점(밀어내기), 땅볼이면 홈에서 포스 아웃시킬 수 있어요.", "force_out");
    if (outs === 2) {
      add(3, `2사: 아웃 하나만 더 잡으면 3아웃으로 공수교대예요.${base && base.some(Boolean) ? " 뜬공이 잡혀도 이닝이 끝나 희생플라이는 나올 수 없어요." : ""}`, "inning_end");
    } else if (outs != null && base) {
      const o = outs ? "1사" : "무사";
      if (base[0] && base[1]) add(3, `${o} ${s.bases}: 내야에 높이 뜬 공이면 심판이 인필드 플라이를 선고해 타자가 바로 아웃돼요(주자 보호).`, "infield_fly");
      if (base[2]) add(4, `${o} 3루 주자: 외야 뜬공이 잡혀도 3루 주자가 베이스를 밟고 출발해 홈에 들어오면 희생플라이로 1점이에요.`, "sac_fly");
      if (base[0] && !full) add(5, "타자가 땅볼을 치면 1루 주자는 2루로 꼭 가야 해요. 그래서 땅볼 하나로 두 명이 아웃되는 병살이 나올 수 있어요.", "double_play");
      if (outs === 0 && base.some(Boolean) && !base[2]) add(7, "무사에 주자가 있으면, 타자가 아웃되는 대신 주자를 보내는 희생번트를 대기도 해요.", "sac_bunt");
    }
    if (base && (base[1] || base[2]) && !full) add(6, "2루나 3루 주자는 안타 하나면 홈에 들어올 수 있는 자리예요(득점권).", "hit");
    if (k === 2 && base) {
      if (!base[0] || outs === 2) add(8, `${!base[0] ? "1루가 비어 있어서" : "2사라서"} 포수가 세 번째 스트라이크를 놓치면 타자가 1루로 뛸 수 있어요(낫아웃).`, "dropped_third_strike");
      else if (outs != null) add(8, "1루에 주자가 있고 2사 전이라, 포수가 세 번째 스트라이크를 놓쳐도 타자는 그대로 아웃이에요.", "dropped_third_strike");
    }
    if (outs != null && !items.length) add(9, `아웃 3개가 되면 공수교대예요. 지금은 아웃 ${outs}개(${["무사", "1사", "2사"][outs]})예요.`, "inning_end");
    const title = [outs != null ? ["무사", "1사", "2사"][outs] : null, s.bases, name || (m && (b || k) ? `${b}볼 ${k}스트라이크` : null)].filter(Boolean).join(" · ");
    return { title, items: items.sort((x, y) => x.pri - y.pri).slice(0, 3) };
  }

  const VARIANT = { 고의4구: "고의4구! 수비팀 감독이 의사를 전달하면 투구하지 않아도 타자는 1루로 나가요." };
  return { create, LINE, VARIANT, extra, explain };
})();
