"""MLX形式のHaasの重みを、既存のHaasのGGUF（F16かQ8_0）の同じ位置へ書き込んで、新しいGGUFを作る。

見出し（設定、語彙、テンソルの並び）は元のGGUFのまま使い、テンソルの値だけを差し替える。
名前の対応と、畳み込みの前処理（batch normの畳み込み、pointwise_conv1の2分割）は、元の重みから作った値が
元のGGUFと一致することで確かめる（--check）。
使い方: haas_to_gguf.py <MLXのディレクトリ> <元のGGUF> <出力のGGUF> [--check]
"""
import re, shutil, sys
import numpy as np, mlx.core as mx
sys.path.insert(0, __file__.rsplit("/", 1)[0])
import ggufio

BN_EPS = 1e-5  # NeMoのBatchNorm1dの既定値

def source_tensor(name, w):
    """GGUFのテンソル名に対応する値を、MLXの重み`w`（名前→float32のnumpy配列）から作る。"""
    m = re.match(r"blk\.(\d+)\.(.+)", name)
    if m:
        p = f"encoder.layers.{m.group(1)}."; r = m.group(2)
        direct = {"ff1_norm": "norm_feed_forward1", "ff2_norm": "norm_feed_forward2", "attn_norm": "norm_self_att",
                  "conv_norm": "norm_conv", "out_norm": "norm_out",
                  "ff1_up": "feed_forward1.linear1", "ff1_down": "feed_forward1.linear2",
                  "ff2_up": "feed_forward2.linear1", "ff2_down": "feed_forward2.linear2",
                  "attn_q": "self_attn.linear_q", "attn_k": "self_attn.linear_k", "attn_v": "self_attn.linear_v",
                  "attn_out": "self_attn.linear_out", "attn_pos": "self_attn.linear_pos"}
        head, _, tail = r.rpartition(".")
        if head in direct: return w[p + direct[head] + "." + tail]
        if r in ("attn_pos_bias_u", "attn_pos_bias_v"): return w[p + "self_attn." + r[5:]]
        if r == "conv_pw2.weight": return w[p + "conv.pointwise_conv2.weight"][:, 0, :]
        # pointwise_conv1は出力2048ch。前半が値、後半がゲート（GLU）。MLXの形は(出力, 1, 入力)。
        pw1 = w[p + "conv.pointwise_conv1.weight"][:, 0, :]
        half = pw1.shape[0] // 2
        if r == "conv_pw1_a.weight": return pw1[:half]
        if r == "conv_pw1_gate.weight": return pw1[half:]
        # depthwiseの畳み込みへ、直後のbatch normを畳み込む。
        bn = p + "conv.batch_norm."
        scale = w[bn + "weight"] / np.sqrt(w[bn + "running_var"] + BN_EPS)
        if r == "conv_dw.weight": return w[p + "conv.depthwise_conv.weight"][:, :, 0] * scale[:, None]
        if r == "conv_dw.bias": return w[bn + "bias"] - w[bn + "running_mean"] * scale
        raise KeyError(name)
    m = re.match(r"sub\.conv\.(\d)\.(?:(dw|pw)\.)?(weight|bias)", name)
    if m:
        i, kind, tail = int(m.group(1)), m.group(2), m.group(3)
        idx = 0 if i == 0 else (3 * i - 1 if kind == "dw" else 3 * i)
        v = w[f"encoder.pre_encode.conv.{idx}.{tail}"]
        if tail == "bias": return v
        return v.reshape(v.shape[0], v.shape[-1]) if kind == "pw" else v.transpose(0, 3, 1, 2)
    if name.startswith("sub.out."): return w["encoder.pre_encode.out." + name[8:]]
    m = re.match(r"pred\.kda\.(\d)\.(.+)", name)
    if m:
        i, r = m.group(1), m.group(2)
        if r.startswith("norm."): return w[f"decoder.prediction.dec_rnn.norms.{i}.{r[5:]}"]
        L = f"decoder.prediction.dec_rnn.layers.{i}."
        table = {"f_a": "f_proj.0", "f_b": "f_proj.1", "g_a": "g_proj.0", "g_b": "g_proj.1", "a_log": "A_log",
                 "dt_bias": "dt_bias", "q": "q_proj", "k": "k_proj", "v": "v_proj", "b": "b_proj", "o": "o_proj", "o_norm": "o_norm"}
        head, _, tail = r.rpartition(".")
        if r in table: return w[L + table[r]]
        if head.endswith("_conv"): return w[L + head + "1d.weight"][:, 0, :]
        return w[L + table[head] + "." + tail]
    fixed = {"pred.embed.weight": "decoder.prediction.embed.weight", "pred.norm.weight": "decoder.prediction.dec_rnn.final_norm.weight",
             "pred.norm.bias": "decoder.prediction.dec_rnn.final_norm.bias", "joint.out.weight": "joint.joint_net.2.weight",
             "joint.out.bias": "joint.joint_net.2.bias"}
    return w[fixed.get(name, name)]

def q8_0(x):
    """ggmlのQ8_0：32個ごとに、float16の刻み幅（最大絶対値/127）と int8 を32個並べる。"""
    b = x.reshape(-1, 32); d = np.abs(b).max(axis=1) / 127.0
    q = np.where(d[:, None] > 0, np.round(b / np.where(d > 0, d, 1)[:, None]), 0).astype(np.int8)
    out = np.zeros(len(b), dtype=[("d", "<f2"), ("q", "i1", 32)]); out["d"] = d.astype(np.float16); out["q"] = q
    return out.tobytes()

mlx_dir, src, dst = sys.argv[1:4]; check = "--check" in sys.argv
w = {k: np.array(v.astype(mx.float32)) for k, v in mx.load(mlx_dir + "/model.safetensors").items()}
_, kv, tensors, base = ggufio.read(src)
if not check: shutil.copy(src, dst)
f = open(src if check else dst, "rb" if check else "r+b")
worst = 0.0
for t in tensors:
    if t["name"].startswith("frontend."): continue
    x = np.ascontiguousarray(source_tensor(t["name"], w), dtype=np.float32)
    assert list(x.shape) == t["dims"][::-1], (t["name"], x.shape, t["dims"])
    data = {0: lambda: x.tobytes(), 1: lambda: x.astype(np.float16).tobytes(), 8: lambda: q8_0(x)}[t["type"]]()
    f.seek(base + t["offset"])
    if check:
        old = f.read(len(data))
        if t["type"] == 8:
            o = np.frombuffer(old, dtype=[("d", "<f2"), ("q", "i1", 32)]); n = np.frombuffer(data, dtype=o.dtype)
            err = float(np.abs(o["d"].astype(np.float32)[:, None] * o["q"] - n["d"].astype(np.float32)[:, None] * n["q"]).max() / (np.abs(x).max() + 1e-9))
        else:
            dt = np.float32 if t["type"] == 0 else np.float16
            err = float(np.abs(np.frombuffer(old, dt).astype(np.float32) - np.frombuffer(data, dt).astype(np.float32)).max() / (np.abs(x).max() + 1e-9))
        if err > 1e-3: print("MISMATCH", t["name"], err)
        worst = max(worst, err)
    else:
        f.write(data)
f.close()
print("check worst rel err", worst) if check else print("wrote", dst)
