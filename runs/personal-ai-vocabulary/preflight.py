"""学習を開始せず、実データと重みをCPU上で読み込んで損失の計算まで確認する。"""

import json
import os
from pathlib import Path
import sys

import torch
from transformers import AutoTokenizer

# 学習コマンドの引数とローダーをそのまま使う。
script = Path(sys.argv[1])
sys.path.insert(0, str(script.parent))
sys.argv.pop(1)
import train


def main() -> None:
    """全行の入力をトークン化し、開発用の1件でCPU順伝播を確認する。"""
    if os.environ.get("CUDA_VISIBLE_DEVICES") != "":
        raise RuntimeError("事前確認はCUDA_VISIBLE_DEVICESを空にして実行してください")
    args = train.parse_args()
    torch.set_num_threads(2)
    torch.manual_seed(args.seed)
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    pool = train.load_glossary(args.glossary)
    stats = {}
    sample = None
    ids = set()
    for split in ("train", "val"):
        rows = train.read_jsonl(getattr(args, split))
        split_ids = {row["id"] for row in rows}
        if ids & split_ids or len(split_ids) != len(rows):
            raise ValueError(f"{split}のIDが重複しています")
        ids.update(split_ids)
        first = train.load_optional_hyps(rows, getattr(args, f"{split}_asr_run_nohint"))
        asr_file = getattr(args, f"{split}_asr_run_combined")
        combined = train.load_optional_hyps(rows, asr_file)
        qwen = train.load_optional_hyps(rows, getattr(args, f"{split}_asr_run_qwen"))
        glossary = train.load_optional_glossaries(rows, getattr(args, f"{split}_glossary_run"))
        for index, first_pass in enumerate(first):
            if (first_pass is not None and (not qwen[index] or glossary[index] is None)
                    or split == "val" and not first_pass):
                raise ValueError(f"実ASRの入力が揃っていません: {rows[index]['id']}")
        train.validate_selected_glossaries(rows, glossary, pool, args.max_glossary)
        inputs = train.load_inputs(rows, args.input_field, asr_file, split == "train" and args.allow_partial_asr)
        dataset = train.FormatterDataset(
            rows, inputs, pool, tokenizer, args, train=(split == "train"),
            nohint_hyps=first, combined_hyps=combined, qwen_hyps=qwen, selected_glossaries=glossary,
        )
        longest = 0
        for index, record in enumerate(dataset):
            length = len(record["input_ids"])
            if length >= args.max_length or not any(label != train.IGNORE_INDEX for label in record["labels"]):
                raise ValueError(f"入力長または教師トークンを確認してください: {rows[index]['id']}")
            longest = max(longest, length)
        stats[split] = {"rows": len(rows), "max_tokens": longest, "actual_asr": sum(text is not None for text in first)}
        if split == "val":
            sample = dataset[0]
    model = train.load_formatter_model(args.model, dtype=torch.float32, local_files_only=True)
    model.eval()
    pad_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id
    batch = train.make_collator(pad_id)([sample])
    with torch.inference_mode():
        loss = model(**batch).loss
    if not torch.isfinite(loss).item():
        raise ValueError("CPUで計算した損失が有限値ではありません")
    print(json.dumps({"datasets": stats, "cpu_forward": "ok", "training_started": False}, ensure_ascii=False))


if __name__ == "__main__":
    main()
