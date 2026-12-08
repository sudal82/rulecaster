r"""
받아쓰기(Whisper large-v3-turbo) LoRA 학습: 용어를 잘못 받아쓴 곳을 고친 정답으로 다시 가르친다.
  정답: tools/stt_fix_candidates.py로 뽑고 직접 확인해 고친 161문장 (eval_cache/stt_fix/fixes.json)
        + 고칠 것이 없던 문장(지금 받아쓴 글 그대로)을 같은 수의 2배 섞음 → 다른 말을 잊지 않게
  학습 자료는 학습용 실제 해설(정규시즌 12경기 + 개발 12구간)만. 평가 경기(새 경기 10~14차)는 쓰지 않음.

  backend\.venv\Scripts\python.exe -X utf8 tools\whisper_lora.py data    # 소리 잘라 저장 (ffmpeg)
  python -X utf8 tools\whisper_lora.py train                              # LoRA 학습 (GPU, PC 부담 줄인 설정)
  python -X utf8 tools\whisper_lora.py export                             # 합쳐서 실시간용(CTranslate2)으로 변환
  backend\.venv\Scripts\python.exe -X utf8 tools\whisper_lora.py run     # 새 경기 10~14차 받아쓰기 → turbo_ft.json
  python -X utf8 tools\stt_hint.py compare ft                             # 힌트 비교와 같은 표로 비교
"""
import json
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
D = Path("D:/rulecaster_data/models")
HF = D / "whisper-large-v3-turbo-hf"
LORA = D / "whisper_lora"
MERGED = D / "whisper-turbo-ft-hf"
CT2 = D / "whisper-turbo-ft"
OUT = ROOT / "eval_cache/stt_fix"
RATE = 16000
DEV = {"real": "ks4_first5min", "heldout": "ks4_5to10min", "test2": "ks4_10to15min", "test3": "ks4_15to20min", "test4": "ks5_first5min", "test5": "ks3_first5min",
       "test6": "ks2_5to10min", "test7": "ks1_5to10min", "test8": "po1_5to10min", "test9a": "po2_5to10min", "test9b": "spo2_5to10min", "test9c": "wc1_5to10min"}


def seg_file(src):
    return ROOT / (f"eval_cache/rs/{src}/turbo.json" if src.startswith("rs") else f"eval_cache/live_stt/turbo/{src}.json")


def video(src):
    return ROOT / f"videos/{src if src.startswith('rs') else DEV[src]}.mp4"


def data():
    """실시간과 같은 8초 조각 단위로 자름 (한 문장씩 자르면 조각 뒷문장을 빼먹는 버릇이 생김)"""
    import numpy as np
    import gentle  # noqa: F401
    sys.path.insert(0, str(ROOT / "backend"))
    from pipeline import stt
    rng = random.Random(0)
    fixes = json.loads((OUT / "fixes.json").read_text(encoding="utf-8"))
    fixed = {(f["src"], f["idx"]): f["fixed"] for f in fixes}
    cands = {(c["src"], c["idx"]) for c in json.loads((OUT / "candidates.json").read_text(encoding="utf-8"))}
    srcs = sorted({f["src"] for f in fixes} | {p.parent.name for p in (ROOT / "eval_cache/rs").glob("rs*/turbo.json")} | set(DEV))
    chunks = []  # (src, 시작, 끝, 글, 고친 것 있음, 후보 있음)
    for s in srcs:
        segs = json.loads(seg_file(s).read_text(encoding="utf-8"))
        prev = 0.0
        for at in sorted({x["at"] for x in segs}):
            ks = [k for k, x in enumerate(segs) if x["at"] == at]
            a = prev if at - prev <= 8.5 else at - 8.0
            text = " ".join(fixed.get((s, k), segs[k]["text"]) for k in ks)
            chunks.append((s, a, at, text, any((s, k) in fixed for k in ks), any((s, k) in cands for k in ks)))
            prev = at
    fx = [c for c in chunks if c[4]]
    plain = [c for c in chunks if not c[4] and not c[5] and len(c[3]) >= 6]
    keep = fx + rng.sample(plain, min(len(plain), 2 * len(fx)))
    items, audio_dir = [], OUT / "audio_chunk"
    audio_dir.mkdir(exist_ok=True)
    for s in srcs:
        want = [c for c in keep if c[0] == s]
        if not want:
            continue
        au = stt._decode_audio(video(s))
        for _, a, b, text, isfix, _ in want:
            p = audio_dir / f"{s}_{a:.1f}.npy"
            np.save(p, au[int(a * RATE):int(b * RATE)].astype(np.float16))
            items.append({"audio": str(p), "text": text, "fixed": isfix, "src": s})
        print(s, len(want), flush=True)
    (OUT / "whisper_train.json").write_text(json.dumps(items, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"학습 조각 {len(items)} (고친 것 {sum(i['fixed'] for i in items)})")


def train():
    import numpy as np
    import gentle  # noqa: F401
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import WhisperForConditionalGeneration, WhisperProcessor
    torch.cuda.set_per_process_memory_fraction(float(os.getenv("TRAIN_MEM", "0.6")))
    PAUSE = float(os.getenv("TRAIN_PAUSE", "0.5"))
    items = json.loads((OUT / "whisper_train.json").read_text(encoding="utf-8"))
    proc = WhisperProcessor.from_pretrained(HF, language="korean", task="transcribe")
    model = WhisperForConditionalGeneration.from_pretrained(HF, torch_dtype=torch.bfloat16).to("cuda")  # 그래픽 메모리 절반
    model.config.forced_decoder_ids = None
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules=["q_proj", "k_proj", "v_proj", "out_proj"]))
    model.print_trainable_parameters()
    prefix = proc.tokenizer.convert_tokens_to_ids(["<|startoftranscript|>", "<|ko|>", "<|transcribe|>", "<|notimestamps|>"])
    eot = proc.tokenizer.eos_token_id

    def batch(rows):
        feats = proc.feature_extractor([np.load(r["audio"]).astype(np.float32) for r in rows], sampling_rate=RATE, return_tensors="pt").input_features
        toks = [prefix + proc.tokenizer.encode(" " + r["text"], add_special_tokens=False) + [eot] for r in rows]
        L = max(len(t) for t in toks)
        dec = torch.tensor([t[:-1] + [eot] * (L - len(t)) for t in toks])
        lab = torch.tensor([t[1:] + [-100] * (L - len(t)) for t in toks])
        lab[:, :len(prefix) - 1] = -100  # 앞의 언어·작업 표시는 맞히게 하지 않음
        return feats.to("cuda"), dec.to("cuda"), lab.to("cuda")

    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=1e-4)
    BS, EPOCHS, MB = 4, 3, int(os.getenv("TRAIN_MB", "2"))
    steps = EPOCHS * ((len(items) + BS - 1) // BS)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 20) * max(0.0, 1 - s / steps))
    model.train()
    t0, step, losses = time.time(), 0, []
    for ep in range(EPOCHS):
        random.Random(ep).shuffle(items)
        for i in range(0, len(items), BS):
            loss = 0.0
            for j in range(0, BS, MB):  # 2문장씩 나눠 올림
                rows = items[i + j:i + min(j + MB, BS)]
                if not rows:
                    break
                f, d, lab = batch(rows)
                with torch.autocast("cuda", dtype=torch.bfloat16):
                    l = model(input_features=f.to(torch.bfloat16), decoder_input_ids=d, labels=lab).loss * len(rows) / len(items[i:i + BS])
                l.backward()
                loss += l.item()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step(); sched.step(); opt.zero_grad()
            losses.append(loss); step += 1
            time.sleep(PAUSE)
            if step % 20 == 0:
                print(f"step {step}/{steps} loss {sum(losses[-20:]) / 20:.4f} {time.time() - t0:.0f}s", flush=True)
    model.save_pretrained(LORA)
    (OUT / "whisper_train_log.json").write_text(json.dumps({"examples": len(items), "epochs": EPOCHS, "steps": step,
        "first_loss": sum(losses[:20]) / 20, "last_loss": sum(losses[-20:]) / 20, "minutes": (time.time() - t0) / 60}, indent=1), encoding="utf-8")


def export():
    import shutil
    import subprocess
    import torch
    from peft import PeftModel
    from transformers import WhisperForConditionalGeneration, WhisperProcessor
    m = WhisperForConditionalGeneration.from_pretrained(HF, torch_dtype=torch.float16)
    m = PeftModel.from_pretrained(m, LORA).merge_and_unload()
    m.save_pretrained(MERGED)
    WhisperProcessor.from_pretrained(HF).save_pretrained(MERGED)
    for f in ("generation_config.json", "added_tokens.json", "normalizer.json", "preprocessor_config.json", "tokenizer.json", "tokenizer_config.json", "vocab.json", "merges.txt", "special_tokens_map.json"):
        shutil.copy(HF / f, MERGED / f)
    if CT2.exists():
        shutil.rmtree(CT2)
    subprocess.run([sys.executable, "-m", "ctranslate2.converters.transformers", "--model", str(MERGED), "--output_dir", str(CT2),
                    "--copy_files", "tokenizer.json", "preprocessor_config.json", "--quantization", "float16"], check=True)
    print("저장", CT2)


def run():
    import ctypes
    import gentle  # noqa: F401
    sys.path.insert(0, str(ROOT / "backend"))
    d = Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/lib/ollama/cuda_v12"
    if d.exists():
        os.add_dll_directory(str(d)); os.environ["PATH"] = f"{d}{os.pathsep}{os.environ['PATH']}"; ctypes.CDLL(str(d / "cublas64_12.dll"))
    import bench_stt as bs
    from pipeline import stt
    import stt_hint
    m = bs.WhisperModel(str(CT2), device="cuda", compute_type="int8_float16", cpu_threads=2)
    for g, v in stt_hint.GAMES.items():
        a = stt._decode_audio(ROOT / f"videos/{v}.mp4")
        (ROOT / f"eval_cache/{g}/turbo_ft.json").write_text(json.dumps(bs.run_chunk(m, a, {}), ensure_ascii=False), encoding="utf-8")
        print(g, flush=True)


if __name__ == "__main__":
    {"data": data, "train": train, "export": export, "run": run}[sys.argv[1]]()
