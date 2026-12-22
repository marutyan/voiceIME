"""mlx-lmで整形用LLMを動かす推論処理。

プロンプトは`voiceime.formatter.prompt`で作り、学習と同じ形式にする。
指示文の部分のKVキャッシュを事前に作って使い回す方式（`use_prefix_cache`）も選べる。
"""

from __future__ import annotations

import copy
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import mlx.core as mx
from mlx_lm import load, stream_generate
from mlx_lm.models.cache import make_prompt_cache

from voiceime.formatter.glossary import GlossaryEntry
from voiceime.formatter.output_check import RepetitionChecker
from voiceime.formatter.restore import restore_listed_readings
from voiceime.formatter.style import apply_output_style
from voiceime.formatter.prompt import (
    GLOSSARY_HEADER,
    FormatterInput,
    formatter_output_reference_text,
    formatter_input_text,
    needs_special_tokens,
    render_prompt,
)

# 短文にも通常の整形分を確保し、長文では入力token数の1.5倍を上限にする。
# 整形後は入力とほぼ同じ長さなので、表記修正用に50%余裕を残して過剰生成を抑える。
MIN_MAX_TOKENS = 64
MAX_TOKENS_PER_INPUT_TOKEN = 1.5
# 思考出力に対応したモデルが`<think>`を出した場合に取り除くための正規表現。
THINK_PATTERN = re.compile(r"<think>.*?(</think>|$)", re.DOTALL)
# 全層が標準KVCache（巻き戻し可）のモデルで、入力文をドラフト検証する際の先読みtoken数。
FORMATTER_DRAFT_LOOKAHEAD_TOKENS = 8


class _PromptDraftLookup:
    """整形入力のtoken列から、直前文脈に続く候補token列を高速に引く索引。"""

    def __init__(self, draft_ids: list[int]) -> None:
        self._draft_ids = draft_ids
        self._cursor = 0
        self._positions: dict[int, list[int]] = {}
        for index, token_id in enumerate(draft_ids):
            self._positions.setdefault(token_id, []).append(index)

    def propose(self, tokens_so_far: list[int], max_tokens: int) -> tuple[list[int], int]:
        """直前2 token・1 tokenの一致箇所から、現在位置に最も近い後続token列を返す。"""
        if not self._draft_ids or max_tokens <= 0:
            return [], self._cursor
        n_draft = len(self._draft_ids)
        for ngram in (2, 1):
            if len(tokens_so_far) < ngram:
                continue
            pattern = tokens_so_far[-ngram:]
            best: int | None = None
            for pos in self._positions.get(pattern[-1], ()):
                if ngram == 2 and (pos == 0 or self._draft_ids[pos - 1] != pattern[0]):
                    continue
                next_pos = pos + 1
                if next_pos < n_draft and (
                    best is None or abs(next_pos - self._cursor) < abs(best - self._cursor)
                ):
                    best = next_pos
            if best is not None:
                return self._draft_ids[best : best + max_tokens], best
        if len(tokens_so_far) == 1:
            return self._draft_ids[:max_tokens], 0
        return [], self._cursor

    def advance(self, start: int, accepted: int) -> None:
        """直近の検証結果に合わせて、次回の探索基準位置を進める。"""
        self._cursor = start + accepted + 1


@dataclass
class FormatResult:
    """1件の整形結果と、遅延の内訳を見るための計測値。"""

    text: str
    elapsed_s: float
    prompt_tokens: int
    cached_tokens: int
    generation_tokens: int
    prompt_tps: float
    generation_tps: float
    peak_memory_gb: float
    finish_reason: str | None


def _is_trimmable_kv_cache(probe_cache: object) -> bool:
    """全層が巻き戻し可能な標準KVCacheかどうかを判定する。"""
    if not isinstance(probe_cache, Sequence) or not probe_cache:
        return False
    try:
        from mlx_lm.models.cache import KVCache
    except ImportError:
        return False
    return all(
        isinstance(layer_cache, KVCache) and layer_cache.is_trimmable()
        for layer_cache in probe_cache
    )


def _generation_stream():
    """mlx-lmの生成用streamを返す。軽量モック環境では既定streamへフォールバックする。"""
    try:
        from mlx_lm.generate import generation_stream
    except ImportError:
        return mx.default_stream(mx.default_device())
    return generation_stream


class MlxFormatter:
    """MLXの整形用LLMを読み込み、ASRの出力と用語集から整形済みの文を作る。"""

    _can_speculate: bool = False

    def __init__(self, model_path: str, use_prefix_cache: bool = False):
        self.model_path = model_path
        self.model, self.tokenizer = load(model_path)
        self.use_prefix_cache = use_prefix_cache
        self._prefix_tokens: list[int] = []
        self._prefix_cache = None
        if use_prefix_cache:
            self._build_prefix_cache()
        probe_cache = self._prefix_cache if self._prefix_cache is not None else make_prompt_cache(self.model)
        # 全層が標準KVCache（巻き戻し可）の純粋Transformerモデルでは、入力文ドラフト検証を自動で有効にする。
        # ハイブリッド線形Attention（ArraysCache）を含むモデルでは巻き戻しリプレイが遅いため従来のstream_generateを使う。
        self._can_speculate = _is_trimmable_kv_cache(probe_cache)
        eos_ids = getattr(self.tokenizer, "eos_token_ids", None)
        if eos_ids is not None:
            self._eos_ids = {int(token_id) for token_id in eos_ids}
        elif self.tokenizer.eos_token_id is not None:
            self._eos_ids = {int(self.tokenizer.eos_token_id)}
        else:
            self._eos_ids = set()

    def reload_weights(self) -> None:
        """重みをファイルから読み直し、共通部分のKVキャッシュを作り直す。

        長く使わないと重みはスワップへ追い出され、戻すのに数秒かかる。ファイルからなら約0.3秒で済む。
        読み込みに失敗した場合は、元の重みのまま使い続ける。
        """
        from mlx_lm.utils import load_model

        self.model, _ = load_model(Path(self.model_path))
        if self.use_prefix_cache:
            self._build_prefix_cache()

    def _encode(self, text: str) -> list[int]:
        """プロンプト文字列をtoken列にする。BOSの扱いはmlx-lmの`stream_generate`と同じにする。"""
        return self.tokenizer.encode(text, add_special_tokens=needs_special_tokens(self.tokenizer, text))

    def _build_prefix_cache(self) -> None:
        """全ての入力で共通の部分（指示文から用語集の見出しまで）を先に計算し、KVキャッシュとして持つ。

        境界のtoken化が後ろの文字とつながって変わる場合に備え、共通部分の最後の1 tokenはキャッシュに含めない。
        """
        sample = render_prompt(self.tokenizer, "", [])
        prefix_text = sample[: sample.index(GLOSSARY_HEADER) + len(GLOSSARY_HEADER)]
        self._prefix_tokens = self._encode(prefix_text)[:-1]
        self._prefix_cache = make_prompt_cache(self.model)
        self.model(mx.array(self._prefix_tokens)[None], cache=self._prefix_cache)
        mx.eval([c.state for c in self._prefix_cache])

    def format(self, asr_text: str | FormatterInput, glossary: Sequence[GlossaryEntry]) -> FormatResult:
        """1件を貪欲法で整形する。経過時間はプロンプトの作成から出力の確定までを測る。"""
        start = time.perf_counter()
        tokens = self._encode(render_prompt(self.tokenizer, asr_text, glossary))
        source_text = formatter_input_text(asr_text)
        cache = None
        cached = 0
        n = len(self._prefix_tokens)
        if self._prefix_cache is not None and n and tokens[:n] == self._prefix_tokens:
            # キャッシュは生成で書き換わるため、毎回複製して使う。
            cache = copy.deepcopy(self._prefix_cache)
            cached = n
            tokens = tokens[n:]
        output_reference = formatter_output_reference_text(asr_text)
        reference_tokens = self.tokenizer.encode(output_reference, add_special_tokens=False)
        max_tokens = max(MIN_MAX_TOKENS, int(len(reference_tokens) * MAX_TOKENS_PER_INPUT_TOKEN))
        if self._can_speculate and reference_tokens:
            return self._format_speculative(
                tokens=tokens,
                cache=cache,
                cached=cached,
                source_text=source_text,
                reference_tokens=reference_tokens,
                max_tokens=max_tokens,
                glossary=glossary,
                start=start,
            )
        pieces: list[str] = []
        last = None
        stopped_for_repetition = False
        repetition_checker = RepetitionChecker(source_text)
        previous_partial_text = ""
        for response in stream_generate(
            self.model,
            self.tokenizer,
            mx.array(tokens),
            max_tokens=max_tokens,
            prompt_cache=cache,
        ):
            pieces.append(response.text)
            last = response
            partial_text = THINK_PATTERN.sub("", "".join(pieces)).strip()
            if repetition_checker.has_new_repetition_since(previous_partial_text, partial_text):
                stopped_for_repetition = True
                break
            previous_partial_text = partial_text
        text = apply_output_style(THINK_PATTERN.sub("", "".join(pieces)).strip())
        text = restore_listed_readings(text, glossary)
        elapsed = time.perf_counter() - start
        return FormatResult(
            text=text,
            elapsed_s=elapsed,
            prompt_tokens=len(tokens) + cached,
            cached_tokens=cached,
            generation_tokens=last.generation_tokens if last else 0,
            prompt_tps=last.prompt_tps if last else 0.0,
            generation_tps=last.generation_tps if last else 0.0,
            peak_memory_gb=mx.get_peak_memory() / 1e9,
            finish_reason="repetition" if stopped_for_repetition else (last.finish_reason if last else None),
        )

    def _format_speculative(
        self,
        *,
        tokens: list[int],
        cache,
        cached: int,
        source_text: str,
        reference_tokens: list[int],
        max_tokens: int,
        glossary: Sequence[GlossaryEntry],
        start: float,
    ) -> FormatResult:
        """全層KVCacheモデル向けに入力文をドラフト検証し、greedyと等価な出力を高速生成する。"""
        active_cache = cache if cache is not None else make_prompt_cache(self.model)
        gen_stream = _generation_stream()
        prefill_started = time.perf_counter()
        with mx.stream(gen_stream):
            logits = self.model(mx.array(tokens)[None], cache=active_cache)[:, -1, :]
            first_token = int(mx.argmax(logits, axis=-1).item())
        prefill_end = time.perf_counter()
        prompt_tps = len(tokens) / max(1e-6, prefill_end - prefill_started)

        if first_token in self._eos_ids:
            return FormatResult(
                text="",
                elapsed_s=prefill_end - start,
                prompt_tokens=len(tokens) + cached,
                cached_tokens=cached,
                generation_tokens=0,
                prompt_tps=prompt_tps,
                generation_tps=0.0,
                peak_memory_gb=mx.get_peak_memory() / 1e9,
                finish_reason="stop",
            )

        out_tokens = [first_token]
        lookup = _PromptDraftLookup(reference_tokens)
        repetition_checker = RepetitionChecker(source_text)
        previous_partial_text = ""
        stopped_for_repetition = False
        finish_reason = "length"

        while len(out_tokens) < max_tokens:
            remaining = max_tokens - len(out_tokens)
            proposal, proposal_start = lookup.propose(
                out_tokens, min(FORMATTER_DRAFT_LOOKAHEAD_TOKENS, remaining)
            )
            if not proposal:
                with mx.stream(gen_stream):
                    step_logits = self.model(mx.array([[out_tokens[-1]]]), cache=active_cache)[:, -1, :]
                    next_token = int(mx.argmax(step_logits, axis=-1).item())
                if next_token in self._eos_ids:
                    finish_reason = "stop"
                    break
                out_tokens.append(next_token)
            else:
                verify_input = mx.array([[out_tokens[-1], *proposal]])
                with mx.stream(gen_stream):
                    verify_logits = self.model(verify_input, cache=active_cache)
                    predicted = mx.argmax(verify_logits[0], axis=-1).tolist()

                accepted = 0
                hit_eos = False
                for idx, draft_token in enumerate(proposal):
                    pred_token = int(predicted[idx])
                    if pred_token in self._eos_ids:
                        hit_eos = True
                        break
                    if pred_token == draft_token:
                        out_tokens.append(pred_token)
                        accepted += 1
                    else:
                        out_tokens.append(pred_token)
                        break
                else:
                    if len(out_tokens) < max_tokens:
                        bonus_token = int(predicted[len(proposal)])
                        if bonus_token in self._eos_ids:
                            hit_eos = True
                        else:
                            out_tokens.append(bonus_token)

                if hit_eos:
                    finish_reason = "stop"
                    break

                trim_count = len(proposal) - accepted
                if trim_count > 0:
                    for layer_cache in active_cache:
                        layer_cache.trim(trim_count)
                lookup.advance(proposal_start, accepted)

            partial_text = THINK_PATTERN.sub(
                "", self.tokenizer.decode(out_tokens, skip_special_tokens=True)
            ).strip()
            if repetition_checker.has_new_repetition_since(previous_partial_text, partial_text):
                stopped_for_repetition = True
                finish_reason = "repetition"
                break
            previous_partial_text = partial_text

        gen_end = time.perf_counter()
        raw_text = self.tokenizer.decode(out_tokens, skip_special_tokens=True)
        text = apply_output_style(THINK_PATTERN.sub("", raw_text).strip())
        text = restore_listed_readings(text, glossary)
        return FormatResult(
            text=text,
            elapsed_s=gen_end - start,
            prompt_tokens=len(tokens) + cached,
            cached_tokens=cached,
            generation_tokens=len(out_tokens),
            prompt_tps=prompt_tps,
            generation_tps=len(out_tokens) / max(1e-6, gen_end - prefill_end),
            peak_memory_gb=mx.get_peak_memory() / 1e9,
            finish_reason=finish_reason if not stopped_for_repetition else "repetition",
        )
