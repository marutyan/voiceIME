"""音声の無い文を、採用したASR（Haas-ja-v1.0＋用語のヒント）の出力に似せる加工。

`data/text`の`spoken_marked`（フィラーを`{えーと}`、英字で書く語を`[[英字|読み]]`で印付けした話し言葉）から、
ASRが出しそうな文を作る。加工の種類と確率は、dev-sayでHaasの出力と読み上げた文を比べて見えた癖に合わせた。

- フィラーを落としやすい（「えーと」「あの」の約半分が出力に無い）。
- 句読点を自分で付けるため、読点の位置が話し言葉の文とずれる。
- 用語はヒントがあれば英字で正しく書くが、無いと小文字の英字、カタカナ、崩れた綴り、近い音のカタカナになる。
- 英字の前後に空白が入ることがある。
- 文頭の短い語を取り違える、落とす（「あの、バッチサイズ」→「のバッチサイズ」）。

学習中に毎回違う加工をかけるほか、valの入力を一度だけ作ってファイルに残すCLIとしても使う（手元で実行）:
    uv run python train/formatter/asr_noise.py --input data/text/val.jsonl --out runs/<実験名>/val-asrsim.jsonl
"""

from __future__ import annotations

import argparse
import json
import random
import re
from dataclasses import dataclass

# `spoken_marked`の印。1つ目の組がフィラー、2つ目と3つ目の組が英字の表記と読み。
MARK_PATTERN = re.compile(r"\{([^{}]*)\}|\[\[([^|\]]+)\|([^\]]+)\]\]")
# 用語の読みを近い音へ崩すときに差し替えるカタカナ（ASRが取り違えた例「ドッカー」→「ロッカー」を真似る）。
CONFUSABLE_KANA = "アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモラリルレロガギグゲゴダデドバビブベボパピプペポ"
# 文頭を取り違えたときに先頭へ付く文字の例（dev-sayの「a React」「の」など）。
STRAY_HEADS = ("a ", "の", "ん", "え")


@dataclass(frozen=True)
class AsrNoiseConfig:
    """加工の確率。フィラーと用語は1か所ごと、読点は1つごと、その他は1文ごとに独立に引く。"""

    drop_filler: float = 0.5  # フィラーを落とす（直後の読点も落とす）
    term_lower: float = 0.15  # 用語を小文字の英字で書く
    term_katakana: float = 0.15  # 用語を読みのカタカナで書く
    term_misspell: float = 0.08  # 用語の英字の綴りを崩す
    term_kana_typo: float = 0.07  # 用語を近い音のカタカナに崩す
    latin_spaces: float = 0.15  # 英字の用語の前後に空白を入れる
    drop_comma: float = 0.25  # 読点を落とす
    drop_final_period: float = 0.3  # 文末の句点を落とす
    corrupt_head: float = 0.08  # 文頭の1〜2文字を落とすか、余分な文字を付ける


def misspell(surface: str, rng: random.Random) -> str:
    """英字の表記を、ASRが出しがちな崩れ方（1文字の脱落、途中の空白、空白の除去）のどれかにする。"""
    choice = rng.randrange(3)
    if choice == 0 and len(surface) > 3:
        i = rng.randrange(1, len(surface) - 1)
        return surface[:i] + surface[i + 1 :]
    if choice == 1 and len(surface) > 4:
        i = rng.randrange(2, len(surface) - 1)
        return (surface[:i] + " " + surface[i:]).lower()
    return surface.replace(" ", "").lower()


def kana_typo(reading: str, rng: random.Random) -> str:
    """カタカナの読みの1文字を別のカタカナへ差し替える。"""
    i = rng.randrange(len(reading))
    return reading[:i] + rng.choice(CONFUSABLE_KANA) + reading[i + 1 :]


def _render_term(surface: str, reading: str, rng: random.Random, config: AsrNoiseConfig) -> str:
    """1つの用語を、ASRが書きそうな形に変える。"""
    r = rng.random()
    if r < config.term_katakana:
        return reading
    r -= config.term_katakana
    if r < config.term_kana_typo:
        return kana_typo(reading, rng)
    r -= config.term_kana_typo
    if r < config.term_lower:
        text = surface.lower()
    elif r - config.term_lower < config.term_misspell:
        text = misspell(surface, rng)
    else:
        text = surface
    if rng.random() < config.latin_spaces:
        text = f" {text} "
    return text


def simulate_asr_noise(marked: str, rng: random.Random, config: AsrNoiseConfig = AsrNoiseConfig()) -> str:
    """`spoken_marked`の文から、ASRの出力に似せた文を作る。正解の`target_text`は変えない。"""
    pieces: list[str] = []
    pos = 0
    skip_comma = False
    for m in MARK_PATTERN.finditer(marked):
        plain = marked[pos : m.start()]
        if skip_comma and plain[:1] in ("、", ","):
            plain = plain[1:]
        pieces.append(plain)
        skip_comma = False
        if m.group(1) is not None:
            if rng.random() < config.drop_filler:
                skip_comma = True
            else:
                pieces.append(m.group(1))
        else:
            pieces.append(_render_term(m.group(2), m.group(3), rng, config))
        pos = m.end()
    tail = marked[pos:]
    if skip_comma and tail[:1] in ("、", ","):
        tail = tail[1:]
    pieces.append(tail)
    text = "".join(pieces)

    text = "".join(c for c in text if not (c == "、" and rng.random() < config.drop_comma))
    if text.endswith("。") and rng.random() < config.drop_final_period:
        text = text[:-1]
    if len(text) > 4 and rng.random() < config.corrupt_head:
        text = text[rng.randint(1, 2) :] if rng.random() < 0.5 else rng.choice(STRAY_HEADS) + text
    return text.strip()


def main() -> None:
    """manifestの各行に、行のidから決まる乱数で加工をかけ、ASRの推論結果と同じ形式で書き出す。"""
    parser = argparse.ArgumentParser(description="ASRに似せた入力を作り、推論結果の形式で書き出す")
    parser.add_argument("--input", required=True, help="`spoken_marked`を持つJSONL")
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    with open(args.input, encoding="utf-8") as f, open(args.out, "w", encoding="utf-8") as out:
        for line in f:
            row = json.loads(line)
            rng = random.Random(f"{args.seed}-{row['id']}")
            hyp = simulate_asr_noise(row["spoken_marked"], rng)
            record = {"id": row["id"], "system": "asrsim-haas", "stage": "asr", "hyp": hyp, "latency_s": 0.0}
            out.write(json.dumps(record, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
