/**
 * 용어 캐치 (1차: 단어 찾기) — 해설 한 문장에서 사전 용어를 찾는다.
 *   const c = TermCatch.create({ cooldown: 30 })
 *   c.find(text)        → [{ id, word, at }]  (같은 문장 안 순서대로, 중복 없음)
 *   c.fresh(text, t)    → find 결과 중 최근 cooldown초 안에 띄우지 않은 것만
 * 규칙은 tools/draft_term_answers.py(평가 초안)와 같다:
 *   띄어쓰기 무시 · 뜻이 하나뿐인 용어 먼저, 긴 별칭부터 맞춤("볼넷" 안의 "볼"은 따로 세지 않음) · 용어를 품은 일상어(안타깝 등)는 먼저 지움
 */
const TermCatch = (() => {
  const byId = Object.fromEntries(TERMS.terms.map((t) => [t.id, t]));
  const ALIASES = TERMS.terms
    .flatMap((t) => t.aliases.map((a) => ({ a: a.replace(/\s/g, ""), id: t.id, word: a })))
    // 뜻이 하나뿐인 용어를 ◆(문맥 확인) 용어보다 먼저, 그 안에서는 긴 별칭부터 ("땅볼입니다"는 땅볼, "대타 임병욱"은 대타)
    .sort((x, y) => (byId[x.id].context_check - byId[y.id].context_check) || (y.a.length - x.a.length));
  const NOT = TERMS.not_term.map((w) => w.replace(/\s/g, ""));

  function find(text) {
    let s = text.replace(/\s/g, "");
    for (const w of NOT) s = s.split(w).join("□".repeat(w.length));
    const hits = [];
    for (const { a, id, word } of ALIASES) {
      let i = s.indexOf(a);
      while (i >= 0) {
        s = s.slice(0, i) + "■".repeat(a.length) + s.slice(i + a.length);
        if (!hits.some((h) => h.id === id)) hits.push({ id, word, at: i });
        i = s.indexOf(a);
      }
    }
    return hits.sort((x, y) => x.at - y.at);
  }

  function create({ cooldown = 30 } = {}) {
    const last = {};
    return {
      find,
      fresh(text, t) {
        return find(text).filter((h) => {
          if (last[h.id] != null && t - last[h.id] < cooldown) return false;
          last[h.id] = t;
          return true;
        });
      },
      reset() {
        for (const k in last) delete last[k];
      },
    };
  }
  return { create, find, byId };
})();
