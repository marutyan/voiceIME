"""同じ初期値から学習した2つの整形モデル（Hugging Face形式）の重みを、係数で線形に混ぜて保存する。
使い方: soup_local.py <モデルA> <モデルB> <Bの係数> <出力先>
"""
import shutil, sys
from pathlib import Path
import mlx.core as mx

a_dir, b_dir, lam, out = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3]), Path(sys.argv[4])
a = mx.load(str(a_dir / "model.safetensors")); b = mx.load(str(b_dir / "model.safetensors"))
assert set(a) == set(b)
mixed = {}
for k in a:
    assert a[k].shape == b[k].shape and a[k].dtype == b[k].dtype, k
    # 丸めを避けるためfloat32で混ぜてから、元の型へ戻す。
    mixed[k] = ((1 - lam) * a[k].astype(mx.float32) + lam * b[k].astype(mx.float32)).astype(a[k].dtype)
out.mkdir(parents=True, exist_ok=True)
mx.save_safetensors(str(out / "model.safetensors"), mixed, metadata={"format": "pt"})
for f in a_dir.iterdir():
    if f.name not in ("model.safetensors", "soup-audit.json"): shutil.copy(f, out / f.name)
print("saved", out, len(mixed))
