"""Fun-ASR-Nanoの8bit版（mlx-audio-plusで変換されたもの）を、入っているmlx-audioで読むための合わせ込み。

違いは2点。補助部（audio_adaptor）も量子化されていること、出力層（lm_head）が埋め込みと別の重みであること。
"""
import runpy

import mlx.core as mx
from mlx_audio.stt.models.fun_asr_nano.fun_asr_nano import FunASRNano

MODEL_FILE = "models/asr/fun-asr-nano-2512-8bit/model.safetensors"
FunASRNano.model_quant_predicate = lambda self, path, module: path.startswith(("llm.model", "audio_adaptor"))
LM_HEAD = mx.load(MODEL_FILE)["llm.lm_head.weight"]
print("lm_head", LM_HEAD.shape, LM_HEAD.dtype)


def call_with_lm_head(self, input_ids, input_embeddings=None, cache=None):
    if input_embeddings is None:
        input_embeddings = self.llm.model.embed_tokens(input_ids)
    hidden = self.llm.model(inputs_embeds=input_embeddings, cache=cache)
    return hidden @ LM_HEAD.T.astype(hidden.dtype)


FunASRNano.__call__ = call_with_lm_head
_orig_hook = FunASRNano.post_load_hook


def hook_float32(model, model_path):
    """半精度ではLLM部の途中で値があふれてNaNになるため、単精度にする。"""
    model = _orig_hook(model, model_path)
    model.set_dtype(mx.float32)
    return model


FunASRNano.post_load_hook = staticmethod(hook_float32)
runpy.run_module("voiceime.asr.run", run_name="__main__")
