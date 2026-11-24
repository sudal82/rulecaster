/**
 * 장면에 맞는 룰 설명 — 점수판에서 읽은 '직전 → 지금' 상태만으로 문장을 만듦 (AI 생성 아님 → 없는 사실을 지어내지 않음)
 *  caption(type, s, prev): 입문자용 한 줄 자막 (없으면 null → 룰카드 문장)
 *  why(type, s, prev)    : "이 장면에서는" — 왜 이 규칙이 적용됐는지 순서대로
 */
const Explain = (() => {
  const B = ["1루", "2루", "3루"];
  const runs = (s, p) => s.score.away + s.score.home - p.score.away - p.score.home;
  const same = (s, p) => p && p !== s && s.inning === p.inning && s.half === p.half;
  const half = (s) => `${s.inning}회${s.half === "top" ? "초" : "말"}`;
  const outs = (n) => ["무사(아웃 없음)", "1아웃", "2아웃"][n] || "3아웃";
  const outNow = (s, p) => (same(s, p) && s.outs > p.outs ? ` 이제 ${s.outs}아웃.` : "");
  /** 볼넷·사구로 밀려나는 주자 */
  function pushed(p) {
    const out = [];
    if (p.bases[0] && p.bases[1] && p.bases[2]) out.push("3루 주자는 홈으로(1점)");
    if (p.bases[0] && p.bases[1]) out.push("2루 주자는 3루로");
    if (p.bases[0]) out.push("1루 주자는 2루로");
    return out;
  }
  /** 주자 한 명만 한 자리 움직였을 때 [어디서, 어디로] */
  function oneMove(s, p) {
    const left = [0, 1, 2].filter((i) => p.bases[i] && !s.bases[i]), came = [0, 1, 2].filter((i) => !p.bases[i] && s.bases[i]);
    return left.length === 1 && came.length === 1 && came[0] > left[0] ? [B[left[0]], B[came[0]]] : null;
  }

  const CAP = {
    strikeout: (s, p) => `스트라이크 3개! 타자는 삼진 아웃이에요.${outNow(s, p)}`,
    walk: (s, p) => {
      const m = same(s, p) ? pushed(p) : [];
      return `볼이 4개! 타자는 볼넷(4구)으로 1루에 나가요.${m.length ? ` 밀려서 ${m.join(", ")} 가요.` : ""}`;
    },
    hbp: (s, p) => {
      const m = same(s, p) ? pushed(p) : [];
      return `투구가 타자 몸에 맞아 1루로 나가요 (사구·몸에 맞는 볼).${m.length ? ` 밀려서 ${m.join(", ")} 가요.` : ""}`;
    },
    sac_bunt: (s, p) => {
      const m = same(s, p) && oneMove(s, p);
      return `번트로 타자는 아웃되고 ${m ? `${m[0]} 주자를 ${m[1]}로` : "주자를 다음 베이스로"} 보냈어요 (희생번트).${outNow(s, p)}`;
    },
    stolen_base: (s, p) => {
      const m = same(s, p) && oneMove(s, p);
      return m ? `${m[0]} 주자가 투구하는 사이 ${m[1]}까지 뛰어 살았어요 (도루).` : null;
    },
    wild_pitch: (s, p) => {
      const m = same(s, p) && oneMove(s, p);
      return m ? `투구가 빠져 ${m[0]} 주자가 ${m[1]}로 갔어요 (폭투).` : null;
    },
    sac_fly: (s, p) => `뜬공으로 타자는 아웃, 그 사이 3루 주자가 홈에 들어왔어요 (희생플라이${same(s, p) && runs(s, p) > 0 ? `, +${runs(s, p)}점` : ""}).`,
    double_play: (s, p) => `연결된 수비로 아웃 2개! 더블 플레이(병살)예요.${same(s, p) ? ` 이제 ${s.outs}아웃.` : ""}`,
    // 안타 뒤 1루가 비어 있으면 타자는 2루(2루타)나 3루(3루타)에 있음 — 타자는 앞 주자를 앞지를 수 없으므로
    hit: (s, p) => {
      const name = s.bases[0] ? "안타" : s.bases[1] ? "2루타" : s.bases[2] ? "3루타" : "안타";
      const r = same(s, p) && runs(s, p) > 0 ? `, +${runs(s, p)}점` : "";
      return name === "안타" ? `안타! 수비가 아웃시키기 전에 타자가 1루에 도착했어요 (${basesText(s)}${r}).` : `${name}! 한 번에 ${name[0]}루까지 갔어요 (${basesText(s)}${r}).`;
    },
    home_run: (s, p) => `홈런! 공이 담장을 넘어 타자와 주자가 모두 홈으로 들어와요${same(s, p) && runs(s, p) > 0 ? ` (+${runs(s, p)}점)` : ""}.`,
    inning_end: (s) => `아웃 3개가 되어 공격과 수비가 바뀌어요. 이제 ${half(s)}.`,
  };

  const WHY = {
    strikeout: (s, p) => [p.strikes === 2 ? "타자는 이미 2스트라이크였어요." : "", "여기서 스트라이크가 하나 더 나오면 세 번째 스트라이크라 타자는 바로 아웃이에요.",
      p.bases.some(Boolean) ? `${basesText(p)}에 있던 주자는 삼진만으로는 움직이지 않아요.` : ""],
    walk: (s, p) => [p.balls === 3 ? "3볼에서 볼이 하나 더 나와 4볼이 됐어요." : "볼 4개면 타자는 치지 않고도 1루로 가요.",
      pushed(p).length ? "1루가 차 있어서 앞 주자들이 한 자리씩 밀려났어요. 비어 있는 베이스 앞의 주자는 그대로예요." : p.bases.some(Boolean) ? "1루가 비어 있어서 다른 주자는 움직이지 않았어요." : ""],
    hbp: (s, p) => ["투구에 맞은 타자는 1루로 갈 권리를 얻어요. 이때 공은 '볼데드'라 다른 플레이는 멈춰요.", pushed(p).length ? "1루가 차 있어서 앞 주자들이 한 자리씩 밀려났어요." : ""],
    sac_bunt: (s, p) => [`${outs(p.outs)}에 ${basesText(p)} 상황이라, 아웃 하나를 주고 주자를 앞으로 보내는 작전이에요.`, "2아웃에서는 타자가 아웃되면 이닝이 끝나기 때문에 쓰지 않아요."],
    sac_fly: (s, p) => ["뜬공이 잡히면 주자는 원래 베이스를 밟고 있다가, 잡힌 뒤에 출발할 수 있어요(태그 업·리터치).", `${outs(p.outs)}이었기 때문에 타자가 아웃돼도 이닝이 끝나지 않아 득점이 인정돼요.`],
    double_play: (s, p) => [p.bases[0] ? "1루에 주자가 있으면 땅볼 때 그 주자는 2루로 꼭 뛰어야 해요. 수비는 2루를 먼저 밟고(포스 아웃), 1루로 던져 타자까지 잡을 수 있어요." : "타자와 주자를 한 번의 플레이로 함께 아웃시켰어요."],
    infield_fly: (s, p) => [`${outs(p.outs)}에 ${basesText(p)}라 인필드 플라이 조건(무사나 1사, 주자 1·2루 또는 만루)에 맞아요.`, "수비가 일부러 떨어뜨려 병살을 노리지 못하게, 잡기 전에 타자를 먼저 아웃시켜요."],
    stolen_base: () => ["투수가 던지기 시작하면 주자는 언제든 뛸 수 있어요. 포수의 송구보다 먼저 베이스에 닿으면 성공이에요."],
    inning_end: (s, p) => [`한 팀이 아웃 3개를 당하면 공격이 끝나요.`, p && p.bases.some(Boolean) ? `${basesText(p)}에 남아 있던 주자는 득점하지 못하고 '잔루'가 돼요.` : ""],
    home_run: (s, p) => [`공이 담장을 넘어가 타자와 주자 모두 홈에 들어왔어요.`, runs(s, p) > 0 ? `${basesText(p) === "주자 없음" ? "주자가 없어서" : `${basesText(p)}에 주자가 있어서`} ${runs(s, p)}점이에요.` : ""],
    hit: (s, p) => ["친 공이 잡히지 않았고, 수비가 아웃시키기 전에 타자가 베이스에 도착했어요.", runs(s, p) > 0 ? `그 사이 주자가 홈을 밟아 ${runs(s, p)}점이 들어왔어요.` : ""],
    ground_out: (s, p) => ["땅볼은 수비가 1루로 던지면, 타자가 도착하기 전에 공을 잡고 베이스만 밟아도 아웃이에요.", runs(s, p) > 0 ? `타자가 아웃되는 동안 주자가 홈에 들어와 ${runs(s, p)}점이 났어요.` : ""],
    fly_out: (s, p) => ["뜬공이 땅에 닿기 전에 잡혀 타자가 아웃됐어요.", p.bases.some(Boolean) ? "주자는 원래 베이스를 다시 밟아야 해서 함부로 뛸 수 없어요." : ""],
    field_out: () => ["친 공이 바로 잡혔거나, 타자보다 공이 먼저 1루에 도착해서 아웃이에요."],
    error: () => ["평범하게 처리할 수 있는 공을 수비가 놓치거나 잘못 던져 주자가 살았어요."],
  };

  const caption = (type, s, p) => (CAP[type] ? CAP[type](s, p) : null);
  function why(type, s, p) {
    if (!p || !WHY[type]) return "";
    const line = p === s ? "" : `직전 ${half(p)} ${outs(p.outs)}, ${p.balls}볼 ${p.strikes}스트라이크, ${basesText(p)} → 지금 ${half(s)} ${outs(s.outs)}, ${basesText(s)}`;
    return [line, WHY[type](s, p).filter(Boolean).join(" ")].filter(Boolean).join("\n");
  }
  return { caption, why };
})();
