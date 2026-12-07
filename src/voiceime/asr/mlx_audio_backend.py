"""mlx-audioでASRを動かす方式。

`MlxAudioLLMTranscriber`は、音声encoderとLLMのdecoderを組み合わせたASR（Qwen3-ASR、Granite Speech）を動かす。
encoder、prefill（音声と指示をLLMへ入れる段）、生成の時間を分けて測るため、各モデルの`generate`と同じ手順を
mlx-audioの内部の関数で組み直している。内部の関数を使うので、mlx-audioの版を`pyproject.toml`で固定する。
用語集は、各モデルの用語の渡し方（Qwen3-ASRはsystem message、Granite Speechは指示文の`Keywords:`）で渡す。

`MlxAudioGenerateTranscriber`は、速度の参考に測るだけのモデル（Nemotron、Voxtral Realtime）を、
mlx-audioの`generate`のまま動かす。時間の内訳は取らず、用語集も使わない。
"""

from __future__ import annotations

import time
from typing import Callable, Literal

import mlx.core as mx
import numpy as np
from mlx_audio.lm.generate import generate_step, generation_stream
from mlx_audio.lm.models.cache import make_prompt_cache
from mlx_audio.lm.sample_utils import make_sampler
from mlx_audio.stt import load
from mlx_audio.stt.models.granite_speech.granite_speech import _resolve_prompt
from mlx_audio.stt.utils import merge_hotwords

from voiceime.asr.base import Term, Transcription

AudioLLMKind = Literal["qwen3-asr", "granite-speech"]

# 1発話で生成するtokenの上限。10秒の発話は100 token未満なので、繰り返しに陥った場合だけ打ち切る値にする。
MAX_TOKENS = 512
# 主ASRの書き起こしをドラフトとして1回のforwardでまとめて検証する先読みtoken数。
# 実音声10発話（k=4,6,8,10）の比較で、中央値・平均とも最速だった8を採用する。
DRAFT_LOOKAHEAD_TOKENS = 8


class _DraftTokenLookup:
    """主ASRの書き起こしtoken列から、直前文脈に続く候補token列を高速に引く索引。"""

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


class MlxAudioLLMTranscriber:
    """mlx-audioで読めるQwen3-ASRかGranite Speechの重みで、温度0（greedy）で書き起こす。"""

    def __init__(self, model_path: str, kind: AudioLLMKind) -> None:
        # Qwen3-ASRの`load`は本体を`_model`に包んで返す。`generate_step`は本体の`__call__`の引数を見るため、本体を使う。
        loaded = load(model_path)
        self.model = getattr(loaded, "_model", loaded)
        self.kind = kind
        self.sampler = make_sampler(0.0)

    def transcribe(self, audio: np.ndarray, glossary: list[Term] | None = None) -> Transcription:
        """log-mel、encoder、prefill、生成の時間を分けて測りながら書き起こす。"""
        surfaces = [term.surface for term in glossary] if glossary else None
        start = time.perf_counter()
        if self.kind == "qwen3-asr":
            features, mask, n_audio_tokens = self.model._preprocess_audio(audio)
            # 言語を指定すると、出力の先頭の言語名の部分を指示側へ入れ、本文だけを生成させる。
            prompt_ids = self.model._build_prompt(
                n_audio_tokens, "Japanese", merge_hotwords(None, surfaces)
            )[0]
            eos_ids = self.model._eos_token_ids()
        else:
            features, n_audio_tokens = self.model._extract_features(mx.array(audio, dtype=mx.float32))
            # 書き起こし（翻訳ではない）を日本語の指定で行う。用語は指示文の末尾に`Keywords: ...`として入る。
            # 句読点と大文字小文字を付ける指示（punctuate）を使う。付けないと英字がすべて小文字になり、他の候補と条件が揃わない。
            instruction = _resolve_prompt("asr", None, None, source_language="ja", hotwords=surfaces, punctuate=True)
            prompt_ids = self.model._build_prompt(n_audio_tokens, instruction)
            eos_ids = {self.model._tokenizer.eos_token_id}
        mx.eval(features)
        logmel_end = time.perf_counter()

        if self.kind == "qwen3-asr":
            audio_features = self.model.get_audio_features(features, mask)
        else:
            audio_features = self.model.get_audio_features(features)
        # Qwen3-ASRは(1, token数)、Granite Speechは(token数,)のtoken列を受け取る。
        # shape: (1, 指示と音声のtoken数, LLMの隠れ次元)
        ids_for_embeds = prompt_ids[None] if self.kind == "qwen3-asr" else prompt_ids
        inputs_embeds = self.model._build_inputs_embeds(ids_for_embeds, audio_features)
        mx.eval(inputs_embeds)
        encoder_end = time.perf_counter()

        tokens: list[int] = []
        first_token_time = None
        for token, _ in generate_step(
            prompt=prompt_ids,
            input_embeddings=inputs_embeds[0],
            model=self.model,
            max_tokens=MAX_TOKENS,
            sampler=self.sampler,
        ):
            if first_token_time is None:
                first_token_time = time.perf_counter()
            if int(token) in eos_ids:
                break
            tokens.append(int(token))
        decode_end = time.perf_counter()
        first_token_time = first_token_time or decode_end

        text = self.model._tokenizer.decode(tokens, skip_special_tokens=True)
        return Transcription(
            text=text.strip(),
            details={
                "logmel_s": logmel_end - start,
                "encoder_s": encoder_end - logmel_end,
                "prefill_s": first_token_time - encoder_end,
                "generate_s": decode_end - first_token_time,
                "n_prompt_tokens": float(prompt_ids.size),
                "n_tokens": float(len(tokens)),
            },
        )

    def transcribe_with_draft(
        self,
        audio: np.ndarray,
        glossary: list[Term] | None = None,
        draft_provider: Callable[[], str | None] | None = None,
    ) -> Transcription:
        """主ASRから遅れて届く書き起こしをドラフト検証に使い、Qwen3-ASRのデコードを高速化する。

        全層のKVキャッシュが巻き戻し可能なgreedy検証のため、通常の書き起こしと等価な出力を保ったまま
        複数tokenを1回のforwardで進める。ドラフト未着時は1 tokenずつ進め、到着後に自動で切り替える。
        """
        if self.kind != "qwen3-asr" or draft_provider is None:
            return self.transcribe(audio, glossary)

        surfaces = [term.surface for term in glossary] if glossary else None
        start = time.perf_counter()
        features, mask, n_audio_tokens = self.model._preprocess_audio(audio)
        prompt_ids = self.model._build_prompt(
            n_audio_tokens, "Japanese", merge_hotwords(None, surfaces)
        )[0]
        eos_ids = self.model._eos_token_ids()
        audio_features = self.model.get_audio_features(features, mask)
        inputs_embeds = self.model._build_inputs_embeds(prompt_ids[None], audio_features)
        cache = make_prompt_cache(self.model)
        if not cache or not all(
            callable(getattr(layer_cache, "is_trimmable", None)) and layer_cache.is_trimmable()
            for layer_cache in cache
        ):
            return self.transcribe(audio, glossary)

        with mx.stream(generation_stream):
            logits = self.model(prompt_ids[None], cache=cache, input_embeddings=inputs_embeds)[
                :, -1, :
            ]
            first_token = int(mx.argmax(logits, axis=-1).item())
        prefill_end = time.perf_counter()

        if first_token in eos_ids:
            return Transcription(
                text="",
                details={
                    "prefill_s": prefill_end - start,
                    "generate_s": 0.0,
                    "n_prompt_tokens": float(prompt_ids.size),
                    "n_tokens": 0.0,
                    "decode_steps": 0.0,
                },
            )

        tokens = [first_token]
        lookup: _DraftTokenLookup | None = None
        draft_checked_empty = False
        decode_steps = 0

        while len(tokens) < MAX_TOKENS:
            if lookup is None and not draft_checked_empty:
                draft_text = draft_provider()
                if draft_text is not None:
                    draft_ids = (
                        self.model._tokenizer.encode(draft_text, add_special_tokens=False)
                        if draft_text
                        else []
                    )
                    if draft_ids:
                        lookup = _DraftTokenLookup(draft_ids)
                    else:
                        draft_checked_empty = True

            remaining = MAX_TOKENS - len(tokens)
            proposal, proposal_start = (
                lookup.propose(tokens, min(DRAFT_LOOKAHEAD_TOKENS, remaining))
                if lookup is not None
                else ([], 0)
            )
            decode_steps += 1
            if not proposal:
                with mx.stream(generation_stream):
                    step_logits = self.model(mx.array([[tokens[-1]]]), cache=cache)[:, -1, :]
                    next_token = int(mx.argmax(step_logits, axis=-1).item())
                if next_token in eos_ids:
                    break
                tokens.append(next_token)
                continue

            verify_input = mx.array([[tokens[-1], *proposal]])
            with mx.stream(generation_stream):
                verify_logits = self.model(verify_input, cache=cache)
                predicted = mx.argmax(verify_logits[0], axis=-1).tolist()

            accepted = 0
            hit_eos = False
            for idx, draft_token in enumerate(proposal):
                pred_token = int(predicted[idx])
                if pred_token in eos_ids:
                    hit_eos = True
                    break
                if pred_token == draft_token:
                    tokens.append(pred_token)
                    accepted += 1
                else:
                    tokens.append(pred_token)
                    break
            else:
                bonus_token = int(predicted[len(proposal)])
                if bonus_token in eos_ids:
                    hit_eos = True
                elif len(tokens) < MAX_TOKENS:
                    tokens.append(bonus_token)

            if hit_eos:
                break

            # 入力した(1 + len(proposal))個のうち、有効なのは末尾の未入力tokenの直前まで(1 + accepted)個。
            trim_count = len(proposal) - accepted
            if trim_count > 0:
                for layer_cache in cache:
                    layer_cache.trim(trim_count)
            if lookup is not None:
                lookup.advance(proposal_start, accepted)

        decode_end = time.perf_counter()
        text = self.model._tokenizer.decode(tokens, skip_special_tokens=True)
        return Transcription(
            text=text.strip(),
            details={
                "prefill_s": prefill_end - start,
                "generate_s": decode_end - prefill_end,
                "n_prompt_tokens": float(prompt_ids.size),
                "n_tokens": float(len(tokens)),
                "decode_steps": float(decode_steps),
            },
        )


class MlxAudioGenerateTranscriber:
    """mlx-audioで読めるモデルを、そのモデルの`generate`（既定の設定）で書き起こす。"""

    def __init__(self, model_path: str, generate_kwargs: dict) -> None:
        self.model = load(model_path)
        self.generate_kwargs = generate_kwargs

    def transcribe(self, audio: np.ndarray, glossary: list[Term] | None = None) -> Transcription:
        """1発話を書き起こす。`glossary`は使わない。"""
        result = self.model.generate(mx.array(audio, dtype=mx.float32), **self.generate_kwargs)
        return Transcription(text=result.text.strip())
