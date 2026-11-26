"""Haasの元の重みと対話版の差分を部位ごとに調べ、部位と係数を選んで混ぜた重みを書き出す。"""
import json, shutil, sys
from collections import defaultdict
from pathlib import Path
import mlx.core as mx
import numpy as np

A = Path("models/asr/haas-ja-v1.0-mlx"); B = Path("models/asr/haas-ja-v1.0-dialogue-mlx")
a = mx.load(str(A / "model.safetensors")); b = mx.load(str(B / "model.safetensors"))
assert set(a) == set(b)

def part(k):
    p = k.split(".")
    if p[0] == "encoder" and p[1] == "layers": return f"encoder.layers.{int(p[2])//6*6:02d}-{int(p[2])//6*6+5:02d}"
    if p[0] == "encoder": return "encoder." + p[1]
    return p[0]

if sys.argv[1] == "stats":
    d2 = defaultdict(float); a2 = defaultdict(float); n = defaultdict(int)
    for k in a:
        x = np.array(a[k].astype(mx.float32)); y = np.array(b[k].astype(mx.float32))
        d2[part(k)] += float(((y - x) ** 2).sum()); a2[part(k)] += float((x ** 2).sum()); n[part(k)] += x.size
    out = {p: {"params": n[p], "rel_delta": (d2[p] / a2[p]) ** 0.5} for p in sorted(n)}
    print(json.dumps(out, indent=1))
else:
    # 引数：出力名 encoderの係数 decoderの係数 jointの係数（0=元、1=対話版）
    name, le, ld, lj = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
    lam = {"encoder": le, "decoder": ld, "joint": lj}
    out = {}
    for k in a:
        l = lam[k.split(".")[0]]
        x = a[k].astype(mx.float32); y = b[k].astype(mx.float32)
        out[k] = ((1 - l) * x + l * y).astype(a[k].dtype)
    dst = Path(f"models/asr/haas-merge-{name}-mlx"); dst.mkdir(exist_ok=True)
    mx.save_safetensors(str(dst / "model.safetensors"), out)
    for f in ("config.json", "frontend.safetensors", "tokenizer.model"): shutil.copy(A / f, dst / f)
    print("saved", dst)
