/**
 * 실시간 중계 보기 — 브라우저 화면 공유(getDisplayMedia)로 중계 화면·소리를 받아 백엔드로 보냄
 *   const s = await LiveInput.start({ roi, video, onMessage, onEnd })
 *   s.now()  : 시작 뒤 흐른 시간(초) = 자막 시각 기준
 *   s.crop   : 중계 영상이 차지하는 부분 {x, y, w, h} (0~1). 탭 전체를 공유했을 때 영상만 잘라 보냄
 *   s.stop()
 */
const LiveInput = (() => {
  const FPS = 2;
  const RATE = 16000;
  const pack = (kind, t, bytes) => {
    const out = new Uint8Array(9 + bytes.byteLength);
    out[0] = kind;
    new DataView(out.buffer).setFloat64(1, t, true);
    out.set(new Uint8Array(bytes.buffer || bytes, bytes.byteOffset || 0, bytes.byteLength), 9);
    return out;
  };

  /** stream을 넘기면 그것을 씀 (시험용: 녹화 영상의 captureStream) */
  async function start({ roi, video, onMessage, onEnd, stream = null }) {
    const media = stream || (await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: 10 }, audio: true }));
    video.srcObject = media;
    video.muted = true; // 공유한 탭에서 이미 소리가 나므로 여기서는 끔
    await video.play();

    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/live`);
    ws.binaryType = "arraybuffer";
    await new Promise((res, rej) => ((ws.onopen = res), (ws.onerror = () => rej(new Error("백엔드 연결 실패")))));
    ws.send(JSON.stringify({ type: "start", roi }));
    const t0 = performance.now();
    const now = () => (performance.now() - t0) / 1000;
    const session = { crop: { x: 0, y: 0, w: 1, h: 1 }, now, media, hasAudio: media.getAudioTracks().length > 0 };
    ws.onmessage = (e) => onMessage(JSON.parse(e.data));

    // 화면: 초당 2장, 1280x720 JPEG
    const cv = document.createElement("canvas");
    cv.width = 1280;
    cv.height = 720;
    const g = cv.getContext("2d");
    const grab = () => {
      if (ws.readyState !== 1 || !video.videoWidth || ws.bufferedAmount > 2e6) return;
      const t = now(), c = session.crop, W = video.videoWidth, H = video.videoHeight;
      g.drawImage(video, c.x * W, c.y * H, c.w * W, c.h * H, 0, 0, cv.width, cv.height);
      cv.toBlob(async (b) => b && ws.readyState === 1 && ws.send(pack(0, t, await b.arrayBuffer())), "image/jpeg", 0.9);
    };
    const timer = roi === "none" ? null : setInterval(grab, 1000 / FPS);

    // 소리: 16kHz 모노 PCM, 0.5초씩
    let ctx = null;
    if (session.hasAudio) {
      ctx = new AudioContext({ sampleRate: RATE });
      const wake = () => ctx.state === "suspended" && ctx.resume();
      wake();
      addEventListener("pointerdown", wake); // 자동재생 정책으로 멈춰 있으면 첫 클릭에 깨움
      const src = ctx.createMediaStreamSource(new MediaStream(media.getAudioTracks()));
      const proc = ctx.createScriptProcessor(8192, 1, 1);
      proc.onaudioprocess = (e) => {
        if (ws.readyState !== 1) return;
        const f = e.inputBuffer.getChannelData(0), pcm = new Int16Array(f.length);
        for (let i = 0; i < f.length; i++) pcm[i] = Math.max(-1, Math.min(1, f[i])) * 32767;
        ws.send(pack(1, now() - f.length / RATE, pcm));
      };
      src.connect(proc);
      proc.connect(ctx.destination); // 출력은 무음 (스피커로 다시 내보내지 않음)
    }

    let stopped = false;
    session.stop = () => {
      if (stopped) return;
      stopped = true;
      clearInterval(timer);
      if (ctx) ctx.close();
      media.getTracks().forEach((t) => t.stop());
      if (ws.readyState === 1) ws.close();
      video.srcObject = null;
      onEnd && onEnd();
    };
    ws.onclose = () => session.stop();
    media.getVideoTracks()[0].addEventListener("ended", session.stop);
    return session;
  }
  return { start };
})();
