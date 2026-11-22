/**
 * 데모 피드 (가짜 인식 결과)
 *
 * 실제 파이프라인에서 백엔드가 WebSocket으로 보내줄 데이터를 흉내냅니다.
 *  - state : 스코어보드 ROI를 OCR한 결과 (GameState)
 *  - stt   : 해당 구간 해설 음성을 STT한 텍스트
 *  - frame : VLM이 호출되었을 때 키프레임을 분석해 돌려줄 결과 (호출 안 되면 사용 안 됨)
 *
 * 이벤트 정답은 여기에 없습니다. 이벤트는 engine.js가 state 변화 + stt로 직접 판단합니다.
 * 가상의 경기이며 팀명은 임의로 지었습니다.
 */

const MockFeed = (() => {
  const base = {
    inning: 7,
    half: "bottom",
    balls: 0,
    strikes: 0,
    outs: 0,
    bases: [false, false, false],
    score: { away: 3, home: 2 },
    teams: { away: "BLU", home: "RED" },
  };

  // [시각(초), 상태 변경분, 해설 STT, VLM 키프레임 결과]
  const raw = [
    [0, {}, "7회말, 레드의 공격이 시작됩니다. 선두타자 타석에 들어섭니다."],
    [4, { balls: 1 }, "초구 바깥쪽으로 빠지는 볼."],
    [8, { strikes: 1 }, "몸쪽 꽉 찬 스트라이크."],
    [12, { strikes: 2 }, "파울. 투 스트라이크가 됩니다."],
    [17, {}, "또 파울! 끈질기게 커트해냅니다."],
    [22, { balls: 2 }, "아, 피치클락 위반입니다. 투수에게 볼이 하나 주어집니다.",
      { desc: "전광판 타이머 0초, 구심이 볼 선언 제스처", confirms: ["pitch_clock"] }],
    [28, { balls: 0, strikes: 0, bases: [true, false, false] },
      "헛스윙 삼진! 아 그런데 공이 뒤로 빠졌어요, 타자 1루로 전력질주! 세이프!"],
    [34, {}, "다음 타자 타석에. 1루 주자 리드 폭을 넓힙니다."],
    [39, { bases: [true, true, false] }, "아 몸쪽 공에 맞습니다. 몸에 맞는 공으로 출루합니다.",
      { desc: "타자가 팔꿈치를 감싸며 1루로 걸어감, 투수 모자 벗고 사과", confirms: ["hbp"] }],
    [46, { balls: 1 }, "초구는 볼."],
    [52, { balls: 0, outs: 1 }, "높이 뜬 공! 유격수 손을 듭니다. 인필드플라이 선언됩니다, 타자 아웃."],
    [59, { bases: [false, true, true] }, "투수 셋포지션에서... 아 멈칫합니다! 보크! 주자들 한 베이스씩 진루합니다."],
    [66, { strikes: 1 }, "ABS 판정 스트라이크! 존 상단에 살짝 걸쳤습니다.",
      { desc: "화면 하단 ABS 존 그래픽, 공 궤적이 존 상단 경계에 걸침", confirms: ["abs"] }],
    [72, { strikes: 0, outs: 2, bases: [false, false, true], score: { away: 3, home: 3 } },
      "외야 깊은 뜬공, 중견수 잡습니다! 3루 주자 태그업, 홈으로! 세이프! 희생플라이로 동점!"],
    [80, { balls: 1 }, "다음 타자 상대로 볼."],
    [84, { balls: 2 }, "볼 투."],
    [88, { balls: 3 }, "볼 쓰리. 투수 흔들립니다."],
    [94, { balls: 0, bases: [true, false, true] }, "볼넷! 1루로 걸어나갑니다."],
    [100, { balls: 1, bases: [false, true, true] }, "원바운드 공을 포수가 놓칩니다! 폭투, 1루 주자 2루까지.",
      { desc: "포수 앞에서 원바운드된 공이 백네트 쪽으로 굴러감", confirms: ["wild_pitch"] }],
    [106, { balls: 0, outs: 3, bases: [false, false, false] },
      "땅볼! 유격수 잡아서 2루 베이스 터치, 포스아웃! 공수가 바뀝니다.",
      { desc: "유격수가 공을 든 채 2루 베이스를 밟음, 주자 도착 전", confirms: ["force_out"] }],
    [113, { inning: 8, half: "top", outs: 0 }, "8회초, 3대3 동점에서 블루의 공격입니다."],
  ];

  let s = base;
  const steps = raw.map(([t, patch, stt, frame]) => {
    s = { ...s, ...patch, score: { ...(patch.score || s.score) }, bases: [...(patch.bases || s.bases)] };
    return { t, state: s, stt, frame: frame || null };
  });

  return { steps, duration: steps[steps.length - 1].t + 6 };
})();
