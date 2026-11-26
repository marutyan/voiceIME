"""発話を含まない音（無音、雑音、通知音）の試験用クリップを作る。何も書き起こさないのが正解。"""
import json, sys, wave
from pathlib import Path
import numpy as np
root = Path(sys.argv[1]); rng = np.random.default_rng(0); SR = 16000; rows = []
def save(name, x):
    x = np.clip(x, -1, 1); 
    with wave.open(str(root / "audio" / f"{name}.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((x * 32767).astype("<i2").tobytes())
    rows.append({"id": name, "audio_path": f"audio/{name}.wav", "spoken_text": "", "target_text": "", "glossary": [], "fillers": 0, "tags": [], "source": "noise"})
def colored(n, power):
    # スペクトルの傾き：0=白、1=ピンク、2=ブラウン
    spec = np.fft.rfft(rng.standard_normal(n)); f = np.fft.rfftfreq(n); f[0] = f[1]
    y = np.fft.irfft(spec / f ** (power / 2), n); return y / np.sqrt((y ** 2).mean())
save("silence-3s", np.zeros(3 * SR))
for kind, p in (("white", 0), ("pink", 1), ("brown", 2)):
    for rms in (0.003, 0.01, 0.03, 0.1):
        for sec in (2, 6):
            save(f"{kind}-rms{rms}-{sec}s", colored(sec * SR, p) * rms)
t = np.arange(4 * SR) / SR
save("hum50-4s", 0.05 * np.sin(2 * np.pi * 50 * t) + 0.02 * np.sin(2 * np.pi * 150 * t))
for f in sorted((root / "sys").glob("*.wav")):
    with wave.open(str(f)) as w: x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
    for reps in (1, 3):
        y = np.concatenate([np.zeros(SR // 2)] + [np.concatenate([x, np.zeros(SR // 4)])] * reps + [np.zeros(SR // 2)])
        save(f"sys-{f.stem}-x{reps}", y + colored(len(y), 1) * 0.002)
(root / "manifest.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
print(len(rows), "clips")
