"""GGUFの見出しに整数の設定値を1つ足した複製を作る（テンソルの中身は変えない）。
使い方: gguf_add_kv.py <元のGGUF> <出力> <キー> <uint32の値>
"""
import struct, sys
sys.path.insert(0, __file__.rsplit("/", 1)[0])
import ggufio

src, dst, key, value = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
ver, kv, tensors, base = ggufio.read(src)
assert key not in kv, "既にあるキー"
align = kv.get("general.alignment", 32)
with open(src, "rb") as f:
    head = f.read(base)
    magic, ver, nt, nkv = struct.unpack("<4sIQQ", head[:24])
    # テンソル情報の開始位置：末尾から、各テンソル情報の長さを引いて求める。
    info_len = sum(8 + len(t["name"].encode()) + 4 + 8 * len(t["dims"]) + 12 for t in tensors)
    # 見出しの実際の終わり（整列前）を、先頭から読み直して求める。
    g = open(src, "rb"); g.seek(24)
    for _ in range(nkv):
        ggufio._str(g); t, = struct.unpack("<I", g.read(4)); ggufio._val(g, t)
    kv_end = g.tell(); g.close()
    kv_bytes = head[24:kv_end]; info_bytes = head[kv_end:kv_end + info_len]
    new_kv = struct.pack("<Q", len(key.encode())) + key.encode() + struct.pack("<II", 4, value)  # 型4=uint32
    out_head = struct.pack("<4sIQQ", magic, ver, nt, nkv + 1) + kv_bytes + new_kv + info_bytes
    out_head += b"\x00" * ((-len(out_head)) % align)
    with open(dst, "wb") as o:
        o.write(out_head)
        f.seek(base)
        while chunk := f.read(1 << 24):
            o.write(chunk)
v2, kv2, t2, b2 = ggufio.read(dst)
assert kv2[key] == value and [x["offset"] for x in t2] == [x["offset"] for x in tensors]
print("wrote", dst, key, value)
