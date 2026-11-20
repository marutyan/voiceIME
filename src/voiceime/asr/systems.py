"""比べるASRの候補を名前で登録し、名前から`Transcriber`を作る。

候補を足すときは`MODELS`へ1行足す。重みの取得元（Hugging Faceのrepoか、変換済みのlocal directory）もここに置き、
結果の記録（`run.py`のmeta）からどの重みを使ったか追えるようにする。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from voiceime.asr.base import Transcriber

# 変換・量子化した重みの置き場所。Gitに入れない大きなファイルのため、本体のrepositoryの`models/`の下へ置く。
LOCAL_MODEL_DIR = "/Users/marutyan/PrivateDev/voiceIME/models/asr"

Backend = Literal["mlx-whisper", "parakeet-mlx", "sherpa-onnx", "whisperkit"]


@dataclass(frozen=True)
class ModelSpec:
    """1つの候補の実装の種類と重みの取得元。`files`はsherpa-onnxのencoder、decoder、joinerのファイル名。"""

    backend: Backend
    source: str
    files: tuple[str, str, str] | None = None


MODELS: dict[str, ModelSpec] = {
    # OpenAIのWhisper。fp16はmlx-communityの変換済みの重み、q8とq4はそれを`convert.py quantize`で量子化したもの。
    "whisper-large-v3": ModelSpec("mlx-whisper", "mlx-community/whisper-large-v3-mlx"),
    "whisper-large-v3-q8": ModelSpec("mlx-whisper", f"{LOCAL_MODEL_DIR}/whisper-large-v3-q8"),
    "whisper-large-v3-q4": ModelSpec("mlx-whisper", f"{LOCAL_MODEL_DIR}/whisper-large-v3-q4"),
    "whisper-large-v3-turbo": ModelSpec("mlx-whisper", "mlx-community/whisper-large-v3-turbo"),
    "whisper-large-v3-turbo-q8": ModelSpec("mlx-whisper", f"{LOCAL_MODEL_DIR}/whisper-large-v3-turbo-q8"),
    "whisper-large-v3-turbo-q4": ModelSpec("mlx-whisper", f"{LOCAL_MODEL_DIR}/whisper-large-v3-turbo-q4"),
    # kotoba-whisper。transformers形式を`convert.py hf`でfp16へ変換し、q8とq4はそれを量子化したもの。
    "kotoba-whisper-bilingual-v1.0": ModelSpec("mlx-whisper", f"{LOCAL_MODEL_DIR}/kotoba-whisper-bilingual-v1.0"),
    "kotoba-whisper-bilingual-v1.0-q8": ModelSpec(
        "mlx-whisper", f"{LOCAL_MODEL_DIR}/kotoba-whisper-bilingual-v1.0-q8"
    ),
    "kotoba-whisper-bilingual-v1.0-q4": ModelSpec(
        "mlx-whisper", f"{LOCAL_MODEL_DIR}/kotoba-whisper-bilingual-v1.0-q4"
    ),
    "kotoba-whisper-v2.2": ModelSpec("mlx-whisper", f"{LOCAL_MODEL_DIR}/kotoba-whisper-v2.2"),
    "kotoba-whisper-v2.2-q8": ModelSpec("mlx-whisper", f"{LOCAL_MODEL_DIR}/kotoba-whisper-v2.2-q8"),
    "kotoba-whisper-v2.2-q4": ModelSpec("mlx-whisper", f"{LOCAL_MODEL_DIR}/kotoba-whisper-v2.2-q4"),
    # NVIDIAのParakeetの日本語版（TDT-CTC、0.6B）をMLXへ変換した重み。
    "parakeet-tdt_ctc-0.6b-ja": ModelSpec("parakeet-mlx", "mlx-community/parakeet-tdt_ctc-0.6b-ja"),
    # ReazonSpeechのk2版（Zipformer transducer）。日本語版と、日英を学習した版。
    "reazonspeech-k2-v2": ModelSpec(
        "sherpa-onnx",
        "reazon-research/reazonspeech-k2-v2",
        ("encoder-epoch-99-avg-1.onnx", "decoder-epoch-99-avg-1.onnx", "joiner-epoch-99-avg-1.onnx"),
    ),
    "reazonspeech-k2-v2-int8": ModelSpec(
        "sherpa-onnx",
        "reazon-research/reazonspeech-k2-v2",
        ("encoder-epoch-99-avg-1.int8.onnx", "decoder-epoch-99-avg-1.int8.onnx", "joiner-epoch-99-avg-1.int8.onnx"),
    ),
    "reazonspeech-k2-v2-ja-en": ModelSpec(
        "sherpa-onnx",
        "csukuangfj/reazonspeech-k2-v2-ja-en",
        ("encoder-epoch-35-avg-1.onnx", "decoder-epoch-35-avg-1.onnx", "joiner-epoch-35-avg-1.onnx"),
    ),
    # WhisperKit（Core MLでencoderをNeural Engineへ載せる）。名前は`whisperkit-cli --model`へ渡す値。
    # v20240930はOpenAIのlarge-v3-turbo。WhisperKitのREADMEでは`_turbo`がmacOSで最速の推奨版、`_626MB`が重みの圧縮版。
    "whisperkit-large-v3-v20240930_turbo": ModelSpec("whisperkit", "large-v3-v20240930_turbo"),
    "whisperkit-large-v3-v20240930_626MB": ModelSpec("whisperkit", "large-v3-v20240930_626MB"),
}


def build_transcriber(spec: ModelSpec, decode_mode: str) -> Transcriber:
    """候補の定義から`Transcriber`を作る（モデルの読み込みを含む）。WhisperKitは別の経路で動かす。"""
    if spec.backend == "mlx-whisper":
        from voiceime.asr.mlx_whisper_backend import MLXWhisperTranscriber

        return MLXWhisperTranscriber(spec.source, decode_mode)  # type: ignore[arg-type]
    if spec.backend == "parakeet-mlx":
        from voiceime.asr.parakeet_backend import ParakeetTranscriber

        return ParakeetTranscriber(spec.source)
    if spec.backend == "sherpa-onnx":
        from voiceime.asr.sherpa_backend import SherpaTransducerTranscriber

        assert spec.files is not None
        return SherpaTransducerTranscriber(spec.source, *spec.files)
    raise ValueError(f"{spec.backend}は`Transcriber`を作らない")
