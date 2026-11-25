/**
 * 학습한 해설 분류기 (tools/train_commentary.py) — 받아쓰기가 틀려도 소리가 비슷하면 알아챔
 * 규칙(commentary.js)이 못 찾은 문장에서만 씀. τ 이상일 때만 인정
 */
const CommentaryML = (() => {
  const M = COMMENTARY_MODEL;
  const bin = atob(M.w), W = new Int8Array(bin.length);
  for (let i = 0; i < bin.length; i++) W[i] = bin.charCodeAt(i);
  const CRC = (() => {
    const t = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      t[n] = c >>> 0;
    }
    return t;
  })();
  const enc = new TextEncoder();
  function hash(s) {
    let c = 0xffffffff;
    for (const b of enc.encode(s)) c = CRC[(c ^ b) & 255] ^ (c >>> 8);
    return ((c ^ 0xffffffff) >>> 0) % M.dim;
  }
  function jamo(t) {
    let out = "";
    for (const ch of t.replace(/\d/g, (d) => "영일이삼사오육칠팔구"[d])) {
      const c = ch.charCodeAt(0) - 0xac00;
      if (c >= 0 && c < 11172) out += String.fromCharCode(0x1100 + Math.floor(c / 588), 0x1161 + Math.floor((c % 588) / 28)) + (c % 28 ? String.fromCharCode(0x11a7 + (c % 28)) : "");
      else if (/\s/.test(ch) && out && !out.endsWith(" ")) out += " ";
    }
    return out.trim();
  }
  function proba(text) {
    const j = ` ${jamo(text)} `, f = new Set();
    for (let n = 3; n <= 6; n++) for (let i = 0; i + n <= j.length; i++) f.add(hash(j.slice(i, i + n)));
    const v = 1 / Math.sqrt(Math.max(1, f.size));
    const z = M.cls.map((_, c) => {
      let s = 0;
      for (const h of f) s += W[c * M.dim + h];
      return s * v * M.scale[c] + M.b[c];
    });
    const mx = Math.max(...z), e = z.map((x) => Math.exp(x - mx)), sum = e.reduce((a, b) => a + b, 0);
    return e.map((x) => x / sum);
  }
  /** @returns {type, p} | null — 'out'은 타구 아웃(field_out) 카드 */
  function detect(text, tau = M.tau) {
    const p = proba(text);
    let k = 1;
    for (let i = 2; i < p.length; i++) if (p[i] > p[k]) k = i;
    if (p[k] < tau) return null;
    return { type: M.cls[k] === "out" ? "field_out" : M.cls[k], p: p[k] };
  }
  return { proba, detect, TAU: M.tau };
})();
