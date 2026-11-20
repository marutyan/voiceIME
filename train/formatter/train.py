"""整形用LLMの教師あり学習（蒸留）。ColabのGPUで実行する。

入力は`data/text/train.jsonl`と`val.jsonl`（`docs/PLAN.md`の形式で、`spoken_text`、`target_text`、`glossary`を持つ）。
プロンプトは`voiceime.formatter.prompt`で作り、手元の推論と同じ形式にする。
LoRAと全パラメータ学習を`--method`で選び、valの損失が最小のcheckpointを`<output-dir>/final`へ保存する
（LoRAの場合は元の重みへ統合して保存し、そのままMLXへ変換できる形にする）。

例（Colab上で実行する。`voiceime`の`src`を`PYTHONPATH`へ入れておく）:
    python train/formatter/train.py --model Qwen/Qwen3.5-0.8B --train data/text/train.jsonl \\
        --val data/text/val.jsonl --method lora --output-dir /content/out
"""

from __future__ import annotations

import argparse
import json
import random
import re
from dataclasses import dataclass
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments

from voiceime.formatter.glossary import (
    DEFAULT_MAX_ENTRIES,
    GlossaryEntry,
    entry_from_record,
    glossary_from_rows,
    load_glossary,
    merge_entries,
    select_glossary,
)
from voiceime.formatter.prompt import needs_special_tokens, render_training_pair
from voiceime.formatter.rules import FILLER_PATTERN

# 損失を計算しない位置のラベル（PyTorchのcross entropyが無視する値）。
IGNORE_INDEX = -100
# ASRに似せた加工で、まとめて消す句読点。
PUNCTUATION_PATTERN = re.compile(r"[、。，．,.!?！？]")


def read_jsonl(path: str | Path) -> list[dict]:
    """1行1件のJSONLを読み込む。"""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_inputs(rows: list[dict], input_field: str, asr_run: str | None) -> list[str]:
    """各行の入力文を返す。`asr_run`があればASRの`hyp`、無ければ`input_field`の欄を使う。"""
    if not asr_run:
        return [r[input_field] for r in rows]
    hyp_by_id = {r["id"]: r["hyp"] for r in read_jsonl(asr_run)}
    missing = [r["id"] for r in rows if r["id"] not in hyp_by_id]
    if missing:
        raise ValueError(f"ASRの結果が無い行が{len(missing)}件あります（例: {missing[:3]}）")
    return [hyp_by_id[r["id"]] for r in rows]


@dataclass
class AsrNoiseConfig:
    """音声の無い文をASRの出力に似せる加工の確率。どれも1件の中で独立に適用する。"""

    drop_punctuation: float = 0.5  # 文全体の句読点を消す確率
    drop_filler: float = 0.3  # フィラーの1か所ごとに、ASRが聞き落としたとして消す確率
    term_to_katakana: float = 0.5  # 英字で書かれた用語1か所ごとに、カタカナの読みへ戻す確率
    misspell_term: float = 0.2  # 英字のまま残した用語1か所ごとに、綴りを崩す確率


def misspell(surface: str, rng: random.Random) -> str:
    """英字の表記を、ASRが出しがちな形（小文字化、空白の除去、1文字の脱落）のどれかに崩す。"""
    choice = rng.randrange(3)
    if choice == 0:
        return surface.lower()
    if choice == 1 and " " in surface:
        return surface.replace(" ", "")
    if len(surface) > 3:
        i = rng.randrange(1, len(surface) - 1)
        return surface[:i] + surface[i + 1 :]
    return surface.lower()


def simulate_asr_noise(
    text: str, glossary: list[GlossaryEntry], rng: random.Random, config: AsrNoiseConfig
) -> str:
    """音声の無い文に、ASRの出力に似せた加工（句読点の除去、フィラーの一部の脱落、用語の崩れ）をかける。

    正解の`target_text`は変えない。ASRの実際の出力（`--train-asr-run`）が無い文で、入力の分布を近づけるために使う。
    """
    text = FILLER_PATTERN.sub(lambda m: "" if rng.random() < config.drop_filler else m.group(0), text)
    for entry in glossary:
        if entry.surface not in text:
            continue
        pieces = text.split(entry.surface)
        rebuilt = pieces[0]
        for piece in pieces[1:]:
            if entry.readings and rng.random() < config.term_to_katakana:
                replacement = rng.choice(entry.readings)
            elif rng.random() < config.misspell_term:
                replacement = misspell(entry.surface, rng)
            else:
                replacement = entry.surface
            rebuilt += replacement + piece
        text = rebuilt
    if rng.random() < config.drop_punctuation:
        text = PUNCTUATION_PATTERN.sub("", text)
    return text


def augment_glossary(
    retrieved: list[GlossaryEntry],
    gold: list[GlossaryEntry],
    pool: list[GlossaryEntry],
    rng: random.Random,
    drop_prob: float,
    max_distractors: int,
    max_entries: int,
) -> list[GlossaryEntry]:
    """絞り込みの結果から正解の用語を確率`drop_prob`で抜き、無関係な語を混ぜて順序を入れ替える。

    推論時の用語集は、絞り込みの取りこぼしや無関係な語を含む。学習でもその状態を作り、
    用語集に無い語を推測する力と、無関係な語を使わない判断を学ばせる。
    """
    gold_surfaces = {e.surface for e in gold}
    kept = [e for e in retrieved if e.surface not in gold_surfaces or rng.random() >= drop_prob]
    used = {e.surface for e in kept}
    candidates = [e for e in pool if e.surface not in used and e.surface not in gold_surfaces]
    n_distract = min(rng.randint(0, max_distractors), len(candidates), max(0, max_entries - len(kept)))
    kept += rng.sample(candidates, n_distract)
    rng.shuffle(kept)
    return kept[:max_entries]


def tokenize_pair(tokenizer, input_text: str, glossary: list[GlossaryEntry], target: str, max_length: int) -> dict:
    """プロンプトと応答をtoken化し、応答部分だけに損失がかかるラベルを作る。

    プロンプトは推論時と同じく単独でtoken化し、応答は続きとしてtoken化する。
    """
    prompt, completion = render_training_pair(tokenizer, input_text, glossary, target)
    prompt_ids = tokenizer(prompt, add_special_tokens=needs_special_tokens(tokenizer, prompt))["input_ids"]
    completion_ids = tokenizer(completion, add_special_tokens=False)["input_ids"]
    input_ids = (prompt_ids + completion_ids)[:max_length]
    labels = ([IGNORE_INDEX] * len(prompt_ids) + completion_ids)[:max_length]
    return {"input_ids": input_ids, "labels": labels}


class FormatterDataset(torch.utils.data.Dataset):
    """整形の学習例を作るDataset。学習用は取り出すたびに加工と用語集の混ぜ方を変える。

    検証用（`train=False`）は加工をかけず、推論時と同じ絞り込みの結果だけを渡して、checkpoint間で比べられるようにする。
    """

    def __init__(self, rows, inputs, pool, tokenizer, args, train: bool):
        self.rows, self.inputs, self.pool, self.tokenizer, self.args, self.train = rows, inputs, pool, tokenizer, args, train
        self.rng = random.Random(args.seed)
        self.noise = AsrNoiseConfig() if args.asr_noise_prob > 0 else None

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict:
        row, text = self.rows[index], self.inputs[index]
        gold = [entry_from_record(g) for g in row.get("glossary", [])]
        if self.train and self.noise and self.rng.random() < self.args.asr_noise_prob:
            text = simulate_asr_noise(text, gold, self.rng, self.noise)
        retrieved = select_glossary(text, self.pool, self.args.max_glossary)
        if self.train:
            glossary = augment_glossary(
                retrieved, gold, self.pool, self.rng,
                self.args.glossary_drop_prob, self.args.max_distractors, self.args.max_glossary,
            )
        else:
            glossary = retrieved
        return tokenize_pair(self.tokenizer, text, glossary, row["target_text"], self.args.max_length)


def make_collator(pad_id: int):
    """右詰めでpaddingし、paddingの位置は損失から外すcollatorを作る。"""

    def collate(batch: list[dict]) -> dict:
        length = max(len(b["input_ids"]) for b in batch)
        ids = torch.full((len(batch), length), pad_id, dtype=torch.long)
        labels = torch.full((len(batch), length), IGNORE_INDEX, dtype=torch.long)
        mask = torch.zeros((len(batch), length), dtype=torch.long)
        for i, b in enumerate(batch):
            n = len(b["input_ids"])
            ids[i, :n] = torch.tensor(b["input_ids"])
            labels[i, :n] = torch.tensor(b["labels"])
            mask[i, :n] = 1
        return {"input_ids": ids, "labels": labels, "attention_mask": mask}

    return collate


def parse_args() -> argparse.Namespace:
    """コマンドライン引数を読む。"""
    p = argparse.ArgumentParser(description="整形用LLMの教師あり学習")
    p.add_argument("--model", required=True, help="Hugging Faceのrepoかpath")
    p.add_argument("--train", required=True)
    p.add_argument("--val", required=True)
    p.add_argument("--input-field", default="spoken_text", help="入力に使う欄（ASRの出力を入れた欄に差し替えられる）")
    p.add_argument("--train-asr-run", help="学習の入力をASRの推論結果の`hyp`にする")
    p.add_argument("--val-asr-run", help="検証の入力をASRの推論結果の`hyp`にする")
    p.add_argument("--asr-noise-prob", type=float, default=0.0, help="学習例にASRに似せた加工をかける確率")
    p.add_argument("--glossary", help="学習で使う用語集全体（held-out-termsを含めない）。省略時はtrainの`glossary`の和集合")
    p.add_argument("--max-glossary", type=int, default=DEFAULT_MAX_ENTRIES)
    p.add_argument("--glossary-drop-prob", type=float, default=0.15, help="正解の用語を用語集から抜く確率")
    p.add_argument("--max-distractors", type=int, default=8, help="混ぜる無関係な語の最大数")
    p.add_argument("--method", choices=["lora", "full"], default="lora")
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--lora-alpha", type=int, default=32)
    p.add_argument("--lora-dropout", type=float, default=0.05)
    p.add_argument("--learning-rate", type=float, help="省略時はLoRAで2e-4、全パラメータで1e-5")
    p.add_argument("--epochs", type=float, default=3)
    p.add_argument("--batch-size", type=int, default=8)
    p.add_argument("--grad-accum", type=int, default=1)
    p.add_argument("--max-length", type=int, default=1024)
    p.add_argument("--eval-steps", type=int, default=50)
    p.add_argument("--gradient-checkpointing", action="store_true")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--output-dir", required=True)
    return p.parse_args()


def main() -> None:
    """データを読み、学習し、valの損失が最小のcheckpointを統合して保存する。"""
    args = parse_args()
    torch.manual_seed(args.seed)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    train_rows, val_rows = read_jsonl(args.train), read_jsonl(args.val)
    train_inputs = load_inputs(train_rows, args.input_field, args.train_asr_run)
    val_inputs = load_inputs(val_rows, args.input_field, args.val_asr_run)
    # 学習で混ぜる用語はtrainの用語集（または`--glossary`）から選び、valだけにある用語（held-out-termsなど）を学習の入力に出さない。
    # valでは推論時と同じく、全体の用語集からの絞り込みにするため、valの用語を足した集合を使う。
    pool = load_glossary(args.glossary) if args.glossary else glossary_from_rows(train_rows)
    val_pool = merge_entries(pool + glossary_from_rows(val_rows))

    tokenizer = AutoTokenizer.from_pretrained(args.model)
    pad_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id
    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    # bf16が無いGPU（T4）では重みをfp32で持ち、計算だけfp16の自動混合精度にする。
    model = AutoModelForCausalLM.from_pretrained(args.model, dtype=torch.bfloat16 if use_bf16 else torch.float32)
    if args.gradient_checkpointing:
        model.gradient_checkpointing_enable()
        model.config.use_cache = False
    if args.method == "lora":
        from peft import LoraConfig, get_peft_model

        lora = LoraConfig(r=args.lora_r, lora_alpha=args.lora_alpha, lora_dropout=args.lora_dropout,
                          target_modules="all-linear", task_type="CAUSAL_LM")
        model = get_peft_model(model, lora)
        if args.gradient_checkpointing:
            model.enable_input_require_grads()
        model.print_trainable_parameters()
    learning_rate = args.learning_rate or (2e-4 if args.method == "lora" else 1e-5)

    train_set = FormatterDataset(train_rows, train_inputs, pool, tokenizer, args, train=True)
    val_set = FormatterDataset(val_rows, val_inputs, val_pool, tokenizer, args, train=False)
    training_args = TrainingArguments(
        output_dir=str(out / "checkpoints"),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=learning_rate,
        lr_scheduler_type="cosine",
        warmup_steps=0.05,  # 1未満の値は全step数に対する割合（transformers 5系）
        logging_steps=10,
        eval_strategy="steps",
        eval_steps=args.eval_steps,
        save_strategy="steps",
        save_steps=args.eval_steps,
        save_total_limit=2,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        bf16=use_bf16,
        fp16=torch.cuda.is_available() and not use_bf16,
        seed=args.seed,
        data_seed=args.seed,
        dataloader_num_workers=0,  # 加工の乱数を1つの生成器で順に引き、seedで再現できるようにする
        remove_unused_columns=False,
        report_to="none",
    )
    trainer = Trainer(model=model, args=training_args, train_dataset=train_set, eval_dataset=val_set,
                      data_collator=make_collator(pad_id))
    trainer.train()
    best_eval = trainer.evaluate()

    final = trainer.model
    if args.method == "lora":
        final = final.merge_and_unload()
    final.save_pretrained(out / "final", safe_serialization=True)
    tokenizer.save_pretrained(out / "final")
    summary = {
        "args": vars(args),
        "learning_rate": learning_rate,
        "best_checkpoint": trainer.state.best_model_checkpoint,
        "best_eval_loss": best_eval["eval_loss"],
        "log_history": trainer.state.log_history,
    }
    (out / "train_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps({k: summary[k] for k in ("best_checkpoint", "best_eval_loss")}, indent=2))


if __name__ == "__main__":
    main()
