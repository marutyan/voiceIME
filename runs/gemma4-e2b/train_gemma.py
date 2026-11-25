"""Gemma 4 E2B を「音声＋用語の一覧 → 整形済みの文」で LoRA 学習する。GPU 1枚（キューが割り当てたもの）で実行する。

設定の出発点は公式の手引き（音声の LoRA）：bf16 で読み込み、音声・画像の塔は凍結し、言語側の
q/k/v/o/gate/up/down に LoRA（r=32、alpha=64、dropout 0）、学習率 1e-4、cosine、warmup 5%、勾配チェックポイント。
指示文と音声の token は損失から外す（gemma_common.mask_labels）。内部valの損失が最小の checkpoint を best として残す。
"""
from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForMultimodalLM, AutoProcessor, Trainer, TrainerCallback, TrainingArguments

from gemma_common import (
    MODEL_ID, FixedDataset, TrainDataset, make_train_collator, read_jsonl,
)
from voiceime.formatter.glossary import load_glossary


def parse_args() -> argparse.Namespace:
    """学習の引数。"""
    p = argparse.ArgumentParser()
    p.add_argument("--train", required=True)
    p.add_argument("--val", required=True, help="内部val（一覧つき）。best の選択に使う")
    p.add_argument("--pool", required=True, help="無作為に混ぜる語の用語集（今の学習と同じ training-glossary-f3.jsonl）")
    p.add_argument("--output-dir", required=True)
    p.add_argument("--max-train-rows", type=int, default=0, help="0なら全行。正なら seed で無作為に選んだ行数")
    p.add_argument("--max-val-rows", type=int, default=0)
    p.add_argument("--epochs", type=float, default=1.0)
    p.add_argument("--max-steps", type=int, default=-1)
    p.add_argument("--batch-size", type=int, default=8)
    p.add_argument("--grad-accum", type=int, default=2)
    p.add_argument("--learning-rate", type=float, default=1e-4)
    p.add_argument("--warmup-ratio", type=float, default=0.05)
    p.add_argument("--eval-steps", type=int, default=250)
    p.add_argument("--logging-steps", type=int, default=25)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--seed", type=int, default=0)
    return p.parse_args()


class StepTimer(TrainerCallback):
    """1ステップの時間（評価を除く）を記録し、所要時間の見積もりに使う。"""

    def __init__(self):
        self.times, self.start = [], None

    def on_step_begin(self, args, state, control, **kwargs):
        self.start = time.perf_counter()

    def on_step_end(self, args, state, control, **kwargs):
        if self.start is not None:
            self.times.append(time.perf_counter() - self.start)


def main() -> None:
    """学習して best の LoRA の重みを <output-dir>/best へ、記録を train_summary.json へ保存する。"""
    args = parse_args()
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = read_jsonl(args.train)
    if args.max_train_rows:
        rows = random.Random(args.seed).sample(rows, args.max_train_rows)
    val_rows = read_jsonl(args.val)
    if args.max_val_rows:
        val_rows = val_rows[: args.max_val_rows]
    pool = load_glossary(args.pool)

    processor = AutoProcessor.from_pretrained(MODEL_ID)
    model = AutoModelForMultimodalLM.from_pretrained(MODEL_ID, dtype=torch.bfloat16, device_map="cuda")
    lora = LoraConfig(
        r=32, lora_alpha=64, lora_dropout=0.0, bias="none", task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        exclude_modules=r"model\.(vision_tower|audio_tower)\..*",
    )
    model = get_peft_model(model, lora)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    print(f"trainable {trainable:,} / {total:,}", flush=True)

    targs = TrainingArguments(
        output_dir=str(out / "checkpoints"),
        num_train_epochs=args.epochs, max_steps=args.max_steps,
        per_device_train_batch_size=args.batch_size, per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.learning_rate, lr_scheduler_type="cosine", warmup_steps=args.warmup_ratio,
        bf16=True, gradient_checkpointing=True, gradient_checkpointing_kwargs={"use_reentrant": False},
        eval_strategy="steps", eval_steps=args.eval_steps, eval_on_start=True,
        save_strategy="steps", save_steps=args.eval_steps, save_total_limit=2,
        load_best_model_at_end=True, metric_for_best_model="eval_loss", greater_is_better=False,
        logging_steps=args.logging_steps, report_to="none", remove_unused_columns=False,
        dataloader_num_workers=args.workers, dataloader_persistent_workers=True,
        seed=args.seed, data_seed=args.seed,
    )
    timer = StepTimer()
    collate = make_train_collator(processor)
    trainer = Trainer(model=model, args=targs, train_dataset=TrainDataset(rows, pool),
                      eval_dataset=FixedDataset(val_rows), data_collator=collate, callbacks=[timer])
    start = time.time()
    trainer.train()
    elapsed = time.time() - start
    trainer.save_model(str(out / "best"))
    processor.save_pretrained(str(out / "best"))

    evals = [h for h in trainer.state.log_history if "eval_loss" in h]
    losses = [h for h in trainer.state.log_history if "loss" in h and "eval_loss" not in h]
    step_times = timer.times[5:] or timer.times
    summary = {
        "args": vars(args), "train_rows": len(rows), "val_rows": len(val_rows),
        "trainable_params": trainable, "total_params": total,
        "best_checkpoint": trainer.state.best_model_checkpoint, "best_eval_loss": trainer.state.best_metric,
        "global_step": trainer.state.global_step, "elapsed_seconds": round(elapsed),
        "mean_step_seconds": round(sum(step_times) / len(step_times), 3),
        "max_memory_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        "eval_history": [{"step": h["step"], "eval_loss": h["eval_loss"]} for h in evals],
        "train_loss_history": [{"step": h["step"], "loss": h["loss"]} for h in losses],
    }
    (out / "train_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if "history" not in k}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
