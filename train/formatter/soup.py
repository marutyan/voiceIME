"""同じ事前学習の重みから全層学習した整形モデル複数本を、全パラメータの単純平均（各1/N）にしてCPUで保存する。

interpolate.py（2本の線形補間）と同じ手順を N 本へ広げたもの。平均は float32 で計算し、元の dtype と
safetensors の形式・メタデータのまま保存する。tokenizer と設定は1本目（seed 0）から写す。
保存後に全テンソルの非有限値を数え、結果を出力先の soup-audit.json に残す。
同じモデルを繰り返し渡すと比率を変えられる。既定の整形モデル F1013-w33 は、F10-keep-soup01 を2回と F13-ctx-p05-soup01 を1回渡して作った。

使い方：python train/formatter/soup.py <出力先> <モデル1> <モデル2> [<モデル3> ...]
"""

import argparse
import json
import shutil
from pathlib import Path

import torch
from safetensors import safe_open
from safetensors.torch import save_file

# 重み以外に、推論で読む設定と tokenizer のファイル。全モデルで同じであることを確かめてから1本目のものを写す。
ASSETS = ("config.json", "generation_config.json", "tokenizer_config.json", "tokenizer.json", "chat_template.jinja")


def check_assets(models: list[Path]) -> None:
    """設定と tokenizer が全モデルで同じでなければ止める。"""
    for asset in ASSETS:
        first = (models[0] / asset).read_bytes()
        for model in models[1:]:
            if (model / asset).read_bytes() != first:
                raise ValueError(f"設定または tokenizer に差がある: {asset}（{models[0]} と {model}）")


def average(models: list[Path]) -> tuple[dict[str, torch.Tensor], dict[str, str], int]:
    """全モデルの同じキーの浮動小数点テンソルを float32 で平均し、元の dtype に戻す。
    浮動小数点でないテンソルは全モデルで一致することを確かめて1本目を使う。"""
    files = [safe_open(m / "model.safetensors", framework="pt", device="cpu") for m in models]
    keys, metadata = set(files[0].keys()), files[0].metadata()
    for f in files[1:]:
        if set(f.keys()) != keys or f.metadata() != metadata:
            raise ValueError("テンソルのキーまたはメタデータが一致しない")
    tensors, floating = {}, 0
    for name in sorted(keys):
        parts = [f.get_tensor(name) for f in files]
        if any(p.shape != parts[0].shape or p.dtype != parts[0].dtype for p in parts):
            raise ValueError(f"テンソルの形または dtype が異なる: {name}")
        if parts[0].is_floating_point():
            total = torch.zeros(parts[0].shape, dtype=torch.float32)
            for p in parts:
                total += p.to(torch.float32)
            tensors[name] = (total / len(parts)).to(parts[0].dtype)
            floating += 1
        else:
            if any(not torch.equal(p, parts[0]) for p in parts[1:]):
                raise ValueError(f"浮動小数点でないテンソルの値が異なる: {name}")
            tensors[name] = parts[0]
    return tensors, metadata, floating


def nonfinite_count(path: Path) -> tuple[int, int]:
    """保存した safetensors を読み直し、（要素数、非有限値の数）を返す。"""
    elements = nonfinite = 0
    with safe_open(path, framework="pt", device="cpu") as f:
        for name in f.keys():
            t = f.get_tensor(name)
            elements += t.numel()
            nonfinite += torch.count_nonzero(~torch.isfinite(t)).item()
    return elements, nonfinite


def main() -> None:
    """平均を作って保存し、非有限値の検査結果を書く。非有限値が1つでもあれば失敗で終える。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("models", type=Path, nargs="+")
    args = parser.parse_args()
    if len(args.models) < 2:
        raise ValueError("平均には2本以上が要る")
    torch.set_num_threads(8)
    check_assets(args.models)
    tensors, metadata, floating = average(args.models)
    args.output.mkdir(parents=True, exist_ok=False)
    for asset in ASSETS:
        shutil.copyfile(args.models[0] / asset, args.output / asset)
    save_file(tensors, args.output / "model.safetensors", metadata=metadata)
    elements, nonfinite = nonfinite_count(args.output / "model.safetensors")
    dtypes = sorted({str(t.dtype) for t in tensors.values()})
    report = {"models": [str(m) for m in args.models], "weight_each": 1 / len(args.models),
              "compute_dtype": "float32", "saved_dtypes": dtypes, "tensors": len(tensors),
              "floating_tensors": floating, "elements": elements, "nonfinite": nonfinite}
    (args.output / "soup-audit.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2), flush=True)
    if nonfinite:
        raise SystemExit(f"平均後に非有限値が {nonfinite} 件ある")


if __name__ == "__main__":
    main()
