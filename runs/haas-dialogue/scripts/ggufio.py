"""GGUF（v3）の見出しを読む最小の実装。テンソルの名前、形、型、データの位置を返す。"""
import struct
SCALAR = {0:"B",1:"b",2:"H",3:"h",4:"I",5:"i",6:"f",7:"?",10:"Q",11:"q",12:"d"}
def _str(f):
    n, = struct.unpack("<Q", f.read(8)); return f.read(n).decode("utf-8", "replace")
def _val(f, t):
    if t in SCALAR: return struct.unpack("<"+SCALAR[t], f.read(struct.calcsize(SCALAR[t])))[0]
    if t == 8: return _str(f)
    if t == 9:
        et, n = struct.unpack("<IQ", f.read(12)); return [_val(f, et) for _ in range(n)]
    raise ValueError(t)
def read(path):
    f = open(path, "rb")
    magic, ver, nt, nkv = struct.unpack("<4sIQQ", f.read(24)); assert magic == b"GGUF", magic
    kv = {}
    for _ in range(nkv):
        k = _str(f); t, = struct.unpack("<I", f.read(4)); kv[k] = _val(f, t)
    tensors = []
    for _ in range(nt):
        name = _str(f); nd, = struct.unpack("<I", f.read(4))
        dims = struct.unpack("<%dQ" % nd, f.read(8*nd)); typ, off = struct.unpack("<IQ", f.read(12))
        tensors.append({"name": name, "dims": list(dims), "type": typ, "offset": off})
    align = kv.get("general.alignment", 32)
    base = (f.tell() + align - 1) // align * align
    f.close()
    return ver, kv, tensors, base
