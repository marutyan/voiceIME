"""Gemma 4 E2B の「音声＋用語の一覧 → 整形済みの文」で、学習と推論が共有するプロンプト・一覧・バッチの作り方。

学習と推論でプロンプトがずれると、学んだ形式と違う入力を渡すことになるため、プロンプトはこのファイルだけで作る。
用語の一覧の作り方（selector の一覧＋無作為の語、正解語を抜かない、上限20）と omitted 語の規則は、
今の整形モデルの学習コード（~/voiceime-work-asrft/f2/source/train_fix.py の augment_glossary と
train_support.py の without_katakana_terms・target_for_inputs）と同じ。認識結果の文は入力に無いので、
target_for_inputs の「認識結果の文に表記がある」条件だけは使えず、一覧に表記がある場合だけ書き換える。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import numpy as np
import soundfile
import torch

from fix_omitted_terms import in_list
from voiceime.formatter.glossary import GlossaryEntry, entry_from_record
from voiceime.formatter.prompt import format_glossary
from voiceime.formatter.style import apply_output_style

MODEL_ID = "google/gemma-4-E2B-it"
SAMPLE_RATE = 16000
# 公式の手引きの上限。材料の監査で30秒を超える行は無いことを確かめてある。
MAX_SECONDS = 30
# 指示文。短く、音声を聞いて整形した文だけを出すことと、一覧の語は一覧の表記で書くことを伝える。
INSTRUCTION = (
    "音声を聞き、整形した文だけを出力してください。"
    "フィラーと言い直す前の語句は消し、句読点を付け、数字は算用数字で書きます。"
    "用語集の「→」の左の読みで話された語は、右の表記で書きます。"
)
# 損失から外す音声の token（音声の開始・音声の埋め込み位置・音声の終了）。公式の手引きと同じ ID。
AUDIO_TOKEN_IDS = (256000, 258881, 258883)
# 応答の直前の印「<|turn>model\n」の token 列。ここまでを損失から外す。
RESPONSE_MARKER = (105, 4368, 107)
IGNORE_INDEX = -100


def read_jsonl(path: str | Path) -> list[dict]:
    """JSONLを順序どおりに読む。"""
    with open(path, encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def prompt_text(glossary: list[GlossaryEntry]) -> str:
    """音声の後に置く文字の部分（指示文と用語集）。用語集の書き方は今の整形モデルと同じ「- 読み → 表記」。"""
    return f"{INSTRUCTION}\n\n用語集:\n{format_glossary(glossary)}"


def user_message(text: str) -> dict:
    """音声1つと文字の部分からなる user の発話。公式の手引きと同じく音声を先に置く。"""
    return {"role": "user", "content": [{"type": "audio", "audio": "clip.wav"}, {"type": "text", "text": text}]}


def load_audio(path: str) -> np.ndarray:
    """16kHz・モノラル・float32 の波形。材料は全部この形式であることを監査済みなので、違えば止める。"""
    wav, sr = soundfile.read(path, dtype="float32")
    if sr != SAMPLE_RATE or wav.ndim != 1:
        raise ValueError(f"{path}: 16kHz・モノラルではない（{sr}Hz、shape {wav.shape}）")
    return wav[: SAMPLE_RATE * MAX_SECONDS]


def augment_glossary(retrieved, gold, pool, rng: random.Random, drop_prob: float, max_distractors: int, max_entries: int):
    """train_fix.py の augment_glossary と同じ処理：正解語を確率 drop_prob で抜き、無関係な語を0〜max_distractors 語混ぜて並べ替える。"""
    gold_surfaces = {e.surface for e in gold}
    kept = [e for e in retrieved if e.surface not in gold_surfaces or rng.random() >= drop_prob]
    used = {e.surface for e in kept}
    candidates = [e for e in pool if e.surface not in used and e.surface not in gold_surfaces]
    n_distract = min(rng.randint(0, max_distractors), len(candidates), max(0, max_entries - len(kept)))
    kept += rng.sample(candidates, n_distract)
    rng.shuffle(kept)
    return kept[:max_entries]


def training_example(row: dict, pool: list[GlossaryEntry], rng: random.Random,
                     drop_prob: float = 0.0, max_distractors: int = 8) -> tuple[list[GlossaryEntry], str]:
    """学習行1つから、取り出すたびに変わる用語の一覧と、その一覧に合う正解文を作る。

    今の学習の設定（F3b-sub、--glossary-drop-prob 0、--max-distractors 8、--max-glossary 20）と同じ。
    """
    spoken = row.get("spoken_text_kana", row.get("spoken_text", ""))
    gold = [e for e in map(entry_from_record, row.get("glossary", [])) if any(r in spoken for r in e.readings)]
    retrieved = [entry_from_record(e) for e in row["selected"]]
    glossary = augment_glossary(retrieved, gold, pool, rng, drop_prob, max_distractors, row.get("glossary_cap", 20))
    excluded = set(row.get("katakana_terms", ()))
    glossary = [e for e in glossary if e.surface not in excluded]
    target = row["target_text"]
    rewrite = row.get("cue_rewrite")
    if rewrite and in_list([{"surface": e.surface} for e in glossary], rewrite["surface"]):
        target = rewrite["target_text"]
    return glossary, apply_output_style(target)


class TrainDataset(torch.utils.data.Dataset):
    """学習行の音声・一覧・正解文。一覧は取り出すたびに torch の乱数から決める（DataLoader の worker ごとに別の乱数列）。"""

    def __init__(self, rows: list[dict], pool: list[GlossaryEntry]):
        self.rows, self.pool = rows, pool

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict:
        row = self.rows[index]
        rng = random.Random(int(torch.randint(0, 2**31 - 1, (1,)).item()))
        glossary, target = training_example(row, self.pool, rng)
        return {"audio": load_audio(row["audio"]), "text": prompt_text(glossary), "target": target}


class FixedDataset(torch.utils.data.Dataset):
    """一覧が決まっている行（内部val・評価）。一覧は保存済みのものをそのまま使う。"""

    def __init__(self, rows: list[dict]):
        self.rows = rows

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict:
        row = self.rows[index]
        glossary = [entry_from_record(e) for e in row["glossary"]]
        return {"audio": load_audio(row["audio"]), "text": prompt_text(glossary),
                "target": apply_output_style(row["target_text"]), "id": row["id"],
                "glossary": [e.surface for e in glossary]}


def mask_labels(input_ids: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
    """応答（整形済みの文と終端の <turn|>）だけに損失がかかるラベルを作る。

    input_ids: [batch, seq]。各行で最後の「<|turn>model\\n」までと、padding・音声の token を IGNORE_INDEX にする。
    印が無い行は全部外す（公式の手引きと同じ）。
    """
    labels = input_ids.clone()
    marker = list(RESPONSE_MARKER)
    for i in range(input_ids.shape[0]):
        ids = input_ids[i].tolist()
        end = None
        for start in range(len(ids) - len(marker), -1, -1):
            if ids[start:start + len(marker)] == marker:
                end = start + len(marker)
                break
        labels[i, : (end if end is not None else len(ids))] = IGNORE_INDEX
    labels[attention_mask == 0] = IGNORE_INDEX
    for token in AUDIO_TOKEN_IDS:
        labels[input_ids == token] = IGNORE_INDEX
    return labels


def make_train_collator(processor):
    """学習・内部val用：プロンプト＋応答を chat template で文字列にし、音声と一緒に processor へ渡してラベルを付ける。"""

    def collate(batch: list[dict]) -> dict:
        texts = [
            processor.apply_chat_template(
                [user_message(b["text"]), {"role": "assistant", "content": [{"type": "text", "text": b["target"]}]}],
                tokenize=False, add_generation_prompt=False,
            )
            for b in batch
        ]
        enc = processor(text=texts, audio=[b["audio"] for b in batch], sampling_rate=SAMPLE_RATE,
                        return_tensors="pt", padding=True)
        enc["labels"] = mask_labels(enc["input_ids"], enc["attention_mask"])
        return dict(enc)

    return collate


def make_generation_collator(processor):
    """推論用：応答の直前までのプロンプトを作る（左詰めの padding）。"""

    def collate(batch: list[dict]) -> dict:
        texts = [processor.apply_chat_template([user_message(b["text"])], tokenize=False, add_generation_prompt=True)
                 for b in batch]
        enc = processor(text=texts, audio=[b["audio"] for b in batch], sampling_rate=SAMPLE_RATE,
                        return_tensors="pt", padding=True)
        return {"inputs": dict(enc), "meta": [{k: b[k] for k in ("id", "glossary", "target")} for b in batch]}

    return collate
