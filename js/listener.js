/**
 * 해설 우선 + 점수판 보조 — 화면(listen.js)과 평가(tools/score_fusion.py)가 똑같이 쓰는 판단 순서
 *   const L = Listener.create({ ml, board });
 *   L.seg(seg)            : 해설 한 문장 → 바로 낼 상황들 (없으면 빈 배열)
 *   L.step(step)          : 점수판이 바뀜 (확정된 스텝)
 *   L.kgraphic(t)         : 탈삼진 그래픽
 *   L.tick(now)           : 기다린 점수판 상황 중 낼 것들
 * 점수판 상황은 WAIT초 기다렸다가, 그동안 해설이 같은 상황을 말했으면 내지 않음 (해설이 1순위)
 */
const Listener = (() => {
  const WAIT = 4;
  const GROUP = [["hit", "error", "fielders_choice"], ["ground_out", "fly_out", "field_out", "force_out", "double_play"], ["fly_out", "field_out", "sac_fly", "tag_up", "infield_fly"], ["home_run", "hit"], ["sac_bunt", "ground_out", "field_out"], ["walk", "hbp"], ["strikeout", "dropped_third_strike", "field_out"], ["stolen_base", "wild_pitch", "balk"]];
  const samePlay = (a, b) => a === b || GROUP.some((g) => g.includes(a) && g.includes(b));

  function create(opts = {}) {
    const segs = [], steps = [], ks = [], wait = [], log = [];
    /** 점수판이 보이면, 규칙상 있을 수 없는 상황은 해설로도 내지 않음 (최근 15초의 상태 중 하나라도 맞으면 인정) */
    const NEED = {
      inning_end: (s) => s.outs === 2,
      double_play: (s) => s.outs < 2 && s.bases.some(Boolean),
      sac_bunt: (s) => s.outs < 2 && s.bases.some(Boolean),
      sac_fly: (s) => s.outs < 2 && s.bases[2],
      infield_fly: (s) => s.outs < 2 && s.bases[0] && s.bases[1],
      tag_up: (s) => s.outs < 2 && s.bases.some(Boolean),
      stolen_base: (s) => s.bases.some(Boolean),
      wild_pitch: (s) => s.bases.some(Boolean),
      balk: (s) => s.bases.some(Boolean),
      force_out: (s) => s.bases[0],
      dropped_third_strike: (s) => s.outs === 2 || !s.bases[0],
    };
    function possible(type, t) {
      if (opts.board === false || !NEED[type] || !steps.length) return true;
      const near = [...steps.filter((x) => x.t <= t).slice(-1), ...steps.filter((x) => x.t > t - 15)];
      // 점수판이 60초 넘게 그대로면(안 보이는 동안) 판단하지 않음
      if (!near.length || t - Math.max(...near.map((x) => x.t)) > 60) return true;
      return near.some((x) => NEED[type](x.state));
    }
    const brainOpts = { ...opts, possible };
    const brain = Commentary.create(brainOpts);
    /** 폭투·도루·보크는 주자가 움직여야 성립 — 점수판에서 t 무렵 주자가 바뀌었는지 */
    const MOVE = new Set(["wild_pitch", "stolen_base", "balk"]);
    const moved = (t) => steps.some((s, i) => i && s.t > t - 15 && s.t < t + 12 && s.state.inning === steps[i - 1].state.inning && s.state.half === steps[i - 1].state.half && (s.state.bases.join() !== steps[i - 1].state.bases.join() || s.state.score.away + s.state.score.home !== steps[i - 1].state.score.away + steps[i - 1].state.score.home));
    let lastRule = null, prevT = null;
    const push = (e) => (log.push(e), e);

    /** 고의4구인지 — 최근 해설에 그렇게 말했으면 이름을 바꿔 설명 */
    const INTENT = /고의\s?(4|사)구|자동\s?(고의)?(4|사)구|1루를\s?채(우는군|웁니다|웠습니다|우네요)|거릅니다|걸러\s?보냅/;
    const intentional = (t) => (segs.some((s) => s.start > t - 30 && s.start < t + 4 && INTENT.test(s.text)) ? { variant: "고의4구" } : {});

    return {
      log,
      /** 받아쓰기가 정확한 모델(turbo)이면 분류기를 끔 — 오감지만 늘었음 (docs/반복학습/5회_받아쓰기.md) */
      setMl: (on) => (brainOpts.ml = on),
      state: () => (steps.length ? steps[steps.length - 1].state : null),
      seg(s) {
        segs.push(s);
        // 점수판이 이미 설명한 같은 플레이면 되풀이하지 않음
        // 단, 점수판은 일반적인 설명(아웃)이나 추론(낫아웃)만 냈는데 해설이 규칙 상황(인필드 플라이·삼진 등)을 또렷이 말하면 해설을 믿음
        return brain.hearAll(s).filter((e) => !log.some((x) => x.src === "board" && samePlay(x.type, e.type) && Math.abs(x.t - e.t) < 25 && !(e.word && x.type !== e.type && !(RULES[e.type] || {}).basic && ((RULES[x.type] || {}).basic || x.type === "dropped_third_strike")))).filter((e) => {
          if (opts.board === false || !steps.length || !MOVE.has(e.type) || moved(e.t)) return true;
          wait.push({ ...e, due: (s.at ?? s.end ?? e.t) + 8, needMove: true, voice: true });
          wait.sort((a, b) => a.due - b.due);
          return false;
        }).map((e) => push({ ...e, src: "voice", ...(e.type === "walk" && INTENT.test(e.quote) ? { variant: "고의4구" } : {}) }));
      },
      /** 'HOME RUN' 그래픽 — 해설이 말하기 전에 바로 */
      hrgraphic(t) {
        if (opts.board === false || log.some((x) => x.type === "home_run" && t - x.t < (x.graphic ? 30 : 40))) return null;
        brain.note("home_run", t);
        return push({ type: "home_run", t, src: "board", graphic: true, conf: 0.95, quote: "", state: steps.length ? steps[steps.length - 1].state : null });
      },
      kgraphic(t) {
        ks.push(t);
        wait.push({ type: "strikeout", t, due: t + WAIT, conf: 0.9 });
      },
      step(st) {
        const prev = steps[steps.length - 1];
        steps.push(st);
        if (opts.board === false || !prev) {
          prevT = st.t;
          return;
        }
        const i = steps.length - 1, due = st.t + WAIT;
        const cut = FeedLogic.cutStrikeout(steps, i, segs);
        if (cut) wait.push({ type: "strikeout", t: cut.t, due, conf: cut.conf, state: cut.state, prev: cut.state });
        const stt = FeedLogic.sttFor(segs, st, prevT, FeedLogic.LAG);
        const since = st.since ?? st.t;
        const o = { learned: opts.learned !== false, last: lastRule, noStrikeout: !!cut || ks.some((k) => (since >= k - 4 && since <= k + 4) || Math.abs(st.t - k) <= 4) };
        const r = Engine.detect(prev.state, st.state, stt, null, false, o);
        prevT = st.t;
        if (r.event) {
          lastRule = { type: r.event.type, state: st.state };
          const turned = prev.state.inning !== st.state.inning || prev.state.half !== st.state.half;
          // 이닝을 끝낸 삼진은 다음 이닝 점수판이 아니라 점수판이 마지막으로 보인 때 일어남
          const at = (type) => (type === "strikeout" && turned && st.t - since > 3 ? since : st.t);
          for (const type of [r.event.type, ...(r.event.also || [])]) wait.push({ type, t: at(type), due, conf: r.event.conf, state: st.state, prev: prev.state, ...(type === "walk" ? intentional(st.t) : {}) });
        } else if (!o.noStrikeout) {
          const b = Plays.basic(prev.state, st.state, stt);
          if (b) wait.push({ type: b.type, t: st.t, since, due, conf: b.conf, state: st.state, prev: prev.state, weak: true });
        }
      },
      tick(now) {
        const out = [];
        while (wait.length && wait[0].due <= now) {
          const w = wait.shift();
          if (w.voice) {
            if (moved(w.t) && !log.some((x) => x.type === w.type && Math.abs(x.t - w.t) < 25)) out.push(push({ ...w, src: "voice" }));
            continue;
          }
          // 해설이 이미 말한 상황이면 생략. 해설 한 번은 점수판 상황 하나만 덮음 (연속 삼진에서 두 번째가 사라지지 않게)
          // 홈런은 중계가 리플레이·세리머니를 보여 주느라 점수판이 1분 넘게 늦게 바뀌기도 함
          const back = w.type === "home_run" ? 75 : 25;
          const said = log.filter((x) => !x.matched && samePlay(x.type, w.type) && x.t >= (w.since ?? w.t) - back && x.t <= w.t + 10 && (x.type === "inning_end") === (w.type === "inning_end"))
            .sort((a, b) => Math.abs(a.t - w.t) - Math.abs(b.t - w.t))[0];
          if (said) {
            said.matched = true;
            continue;
          }
          // 기본 플레이는 근처에 다른 설명이 있으면 내지 않음
          if (w.weak && log.some((x) => Math.abs(x.t - w.t) < 12)) continue;
          out.push(push({ ...w, src: "board", quote: "", matched: true }));
        }
        return out;
      },
    };
  }
  return { create, samePlay };
})();
