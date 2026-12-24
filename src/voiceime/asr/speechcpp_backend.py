"""speech.cpp（ggmlのC++実装、Metal）の`speech worker`で、GGUF形式のHaas-ja-v1.0などを動かす方式。

workerはモデルを1回だけ読み込んで常駐し、標準入出力のJSON Linesで1発話ずつ認識する。
音声は16bitのPCMをbase64で送り、遅延はPython側で送信から結果の受信までを測る（プロセス間の受け渡しを含む）。
Haasでは用語集を`keywords`（1行1語の`表記=読み`）で渡せる。

`speech`は https://github.com/nyosegawa/speech.cpp をcommit 8d18924（0.11.0）、ggmlをcommit 79b50d2で
`cmake -B build && cmake --build build --config Release`（Metal）して作り、`SPEECH_CLI`へ置いた。
Cohere Transcribe 2.0は0.11.0で動かないため、0.17.0のリリース版（`speech-0.17.0-macos-arm64-metal.zip`、
SHA-256 7e64b316…）を`SPEECH_CLI_0_17`へ置いて使う。Haasも同一出力かつ高速なため0.17.0を使う（2026-12-14）。
アプリの既定では、0.17.0を独自に直してビルドした`SPEECH_LIB_CUSTOM`を同じプロセスで呼び、無ければ`SPEECH_CLI_0_17`のworkerを使う。
"""

from __future__ import annotations

import base64
import ctypes
import itertools
import json
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from voiceime.asr.base import SAMPLE_RATE, Term, Transcription

# ローカルでビルドしたspeech.cppの実行ファイル。グローバルにはインストールしない。
SPEECH_CLI = Path("/Users/marutyan/PrivateDev/voiceIME/models/asr/speech.cpp/bin/speech")
# Cohere Transcribe 2.0を動かすspeech.cpp 0.17.0の実行ファイル（GitHubのリリース版）。
SPEECH_CLI_0_17 = Path("/Users/marutyan/PrivateDev/voiceIME/models/asr/speech.cpp-0.17/speech")
# Haas Encoderのキャッシュと、重みをファイルから直接使う修正を組み込んだインプロセスC API用共有ライブラリ。
SPEECH_LIB_CUSTOM = Path("/Users/marutyan/PrivateDev/voiceIME/models/runtime/speech.cpp/build/libspeech.dylib")

# 重みのファイルを先読みするときに1回で読むバイト数と、並列に読むスレッドの数。
# 1本で読むと、追い出された後の準備が約1.5秒、4本なら約0.9秒だった（M3 Pro）。
_PRELOAD_CHUNK_BYTES = 8 << 20
_PRELOAD_THREADS = 4

# speech.h（API v4.6）のオプション番号。
_SPEECH_OPT_LANGUAGE = 1
_SPEECH_OPT_KEYWORDS = 60

_DRAFT_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)
_LIB_LOCK = threading.Lock()
_LOADED_LIBS: dict[Path, ctypes.CDLL] = {}

# 表記に含まれると`keywords`の書式（1行1語、`表記=読み,読み`）を壊す文字。含む語は渡さない。
KEYWORD_FORBIDDEN = (",", "、", "\n", "\r", "=", "\t")


def format_keywords(glossary: list[Term]) -> str:
    """用語集をspeech.cppの`keywords`の書式（1行1語の`表記=読み`）にする。"""
    lines = [
        f"{term.surface}={term.reading}"
        for term in glossary
        if not any(char in term.surface or char in term.reading for char in KEYWORD_FORBIDDEN)
    ]
    return "\n".join(lines)


class SpeechCppWorkerTranscriber:
    """`speech worker`を起動して常駐させ、1発話ずつ認識させる。"""

    def __init__(
        self,
        model_path: str,
        threads: int | None = None,
        cli: Path = SPEECH_CLI,
        request_options: dict[str, str] | None = None,
    ) -> None:
        """`threads`はworkerが使うCPUのthread数。Noneならspeech.cppの既定（高性能コアの数）。

        `request_options`は毎回の認識の要求に足すモデルのオプション（Cohereの`language`など）。
        """
        self.request_options = dict(request_options or {})
        command = [str(cli), "worker", model_path]
        if threads is not None:
            command += ["--threads", str(threads)]
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        )
        ready = self._read_message()
        if ready["type"] != "ready":
            raise RuntimeError(f"speech workerが起動しない：{ready}")
        self.ready = ready
        self._ids = itertools.count()

    def _read_message(self) -> dict:
        """workerの標準出力から1行（JSON）を読む。終了していれば誤りとして止める。"""
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("speech workerが終了した")
        return json.loads(line)

    def _send(self, message: dict) -> None:
        """workerの標準入力へ1行（JSON）を書く。"""
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def transcribe(self, audio: np.ndarray, glossary: list[Term] | None = None) -> Transcription:
        """1発話を送り、終了の知らせ（`end`）の`text`を返す。`glossary`があれば`keywords`として渡す。"""
        request_id = f"u{next(self._ids)}"
        # workerはPCMを`x / 32768`で読むため、同じ尺度で16bitへ丸める。
        pcm = np.clip(np.round(audio * 32768.0), -32768, 32767).astype("<i2").tobytes()
        self._send({"type": "chunk", "id": request_id, "seq": 0, "pcm": base64.b64encode(pcm).decode("ascii")})
        request = {"type": "transcribe", "id": request_id, "sample_rate": SAMPLE_RATE, **self.request_options}
        if glossary:
            request["keywords"] = format_keywords(glossary)
        self._send(request)
        while True:
            message = self._read_message()
            if message.get("id") != request_id or message["type"] == "progress":
                continue
            if message["type"] != "end":
                raise RuntimeError(f"speech workerが認識に失敗した：{message}")
            return Transcription(text=message["text"])

    def close(self) -> None:
        """標準入力を閉じてworkerを終了させる。"""
        self.process.stdin.close()
        self.process.wait(timeout=30)


def _load_speech_lib(lib_path: Path) -> ctypes.CDLL:
    """`libspeech.dylib`をプロセス内で1回だけ読み込み、C APIの型定義を済ませて返す。"""
    resolved = lib_path.resolve()
    with _LIB_LOCK:
        cached = _LOADED_LIBS.get(resolved)
        if cached is not None:
            return cached
        lib = ctypes.CDLL(str(resolved))
        c_void_p = ctypes.c_void_p
        c_char_p = ctypes.c_char_p
        c_int = ctypes.c_int
        c_size_t = ctypes.c_size_t
        c_float_p = ctypes.POINTER(ctypes.c_float)

        lib.speech_load_params_new.argtypes = [ctypes.POINTER(c_void_p)]
        lib.speech_load_params_new.restype = c_int
        lib.speech_load_params_free.argtypes = [c_void_p]
        lib.speech_load_params_free.restype = None
        lib.speech_load_params_set_threads.argtypes = [c_void_p, c_int]
        lib.speech_load_params_set_threads.restype = c_int
        lib.speech_load_params_set_warmup.argtypes = [c_void_p, c_int]
        lib.speech_load_params_set_warmup.restype = c_int
        lib.speech_model_load.argtypes = [c_char_p, c_void_p, ctypes.POINTER(c_void_p)]
        lib.speech_model_load.restype = c_int
        lib.speech_model_free.argtypes = [c_void_p]
        lib.speech_model_free.restype = None
        lib.speech_request_new.argtypes = [c_void_p, ctypes.POINTER(c_void_p)]
        lib.speech_request_new.restype = c_int
        lib.speech_request_free.argtypes = [c_void_p]
        lib.speech_request_free.restype = None
        lib.speech_request_set_audio.argtypes = [c_void_p, c_float_p, c_size_t, c_int]
        lib.speech_request_set_audio.restype = c_int
        lib.speech_request_set_string.argtypes = [c_void_p, c_int, c_char_p]
        lib.speech_request_set_string.restype = c_int
        if hasattr(lib, "speech_request_set_draft_callback"):
            lib.speech_request_set_draft_callback.argtypes = [c_void_p, _DRAFT_CALLBACK, c_void_p]
            lib.speech_request_set_draft_callback.restype = c_int
        lib.speech_transcribe.argtypes = [c_void_p]
        lib.speech_transcribe.restype = c_int
        lib.speech_request_result.argtypes = [c_void_p]
        lib.speech_request_result.restype = c_void_p
        lib.speech_result_text.argtypes = [c_void_p]
        lib.speech_result_text.restype = c_char_p
        lib.speech_last_error.argtypes = []
        lib.speech_last_error.restype = c_char_p

        _LOADED_LIBS[resolved] = lib
        return lib


class SpeechCppDirectTranscriber:
    """`libspeech.dylib`のC APIを同一プロセス内から直接呼び出し、IPCなしで認識する。"""

    def __init__(
        self,
        model_path: str,
        threads: int | None = None,
        lib_path: Path = SPEECH_LIB_CUSTOM,
        request_options: dict[str, str] | None = None,
    ) -> None:
        self._lib = _load_speech_lib(lib_path)
        self.model_path = model_path
        self.request_options = dict(request_options or {})
        self._model = ctypes.c_void_p()

        params = ctypes.c_void_p()
        if self._lib.speech_load_params_new(ctypes.byref(params)) != 0:
            raise RuntimeError(f"speech_load_params_newに失敗: {self._last_error()}")
        try:
            if threads is not None and self._lib.speech_load_params_set_threads(params, threads) != 0:
                raise RuntimeError(f"speech_load_params_set_threadsに失敗: {self._last_error()}")
            if self._lib.speech_load_params_set_warmup(params, 1) != 0:
                raise RuntimeError(f"speech_load_params_set_warmupに失敗: {self._last_error()}")
            if self._lib.speech_model_load(model_path.encode("utf-8"), params, ctypes.byref(self._model)) != 0:
                raise RuntimeError(f"speech_model_loadに失敗: {self._last_error()}")
        finally:
            self._lib.speech_load_params_free(params)

    def _last_error(self) -> str:
        raw = self._lib.speech_last_error()
        return raw.decode("utf-8", errors="replace") if raw else "unknown error"

    def preload(self) -> None:
        """重みのファイル全体を並列に読み、メモリから外れた分を戻す。

        重みはファイルのページをそのまま使う（mmap）ので、先に読めば推論中に1ページずつ読み戻すより速い。
        読んだ内容そのものは使わない。
        """
        with open(self.model_path, "rb", buffering=0) as file:
            size = os.fstat(file.fileno()).st_size

            def read_every_nth(first: int) -> None:
                """担当するスレッドの分だけ、とびとびの区間を読む。"""
                buffer = bytearray(_PRELOAD_CHUNK_BYTES)
                for offset in range(first * len(buffer), size, _PRELOAD_THREADS * len(buffer)):
                    os.preadv(file.fileno(), [buffer], offset)

            with ThreadPoolExecutor(_PRELOAD_THREADS) as pool:
                list(pool.map(read_every_nth, range(_PRELOAD_THREADS)))

    def transcribe(self, audio: np.ndarray, glossary: list[Term] | None = None) -> Transcription:
        """float32の音声配列をそのままC APIへ渡し、認識結果を返す。"""
        return self.transcribe_with_draft(audio, glossary, draft_provider=None)

    def transcribe_with_draft(
        self,
        audio: np.ndarray,
        glossary: list[Term] | None = None,
        draft_provider=None,
    ) -> Transcription:
        """float32の音声配列と任意の遅延ドラフト供給関数をC APIへ渡し、認識結果を返す。"""
        if not self._model:
            raise RuntimeError("speech_modelは既に解放されています")
        req = ctypes.c_void_p()
        if self._lib.speech_request_new(self._model, ctypes.byref(req)) != 0:
            raise RuntimeError(f"speech_request_newに失敗: {self._last_error()}")
        # C側がコールバック戻り値のポインタをコピーするまでbytesを保持する。
        draft_keepalive: list[bytes] = []
        callback_ref = None
        try:
            arr = np.ascontiguousarray(audio, dtype=np.float32)
            ptr = arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            if self._lib.speech_request_set_audio(req, ptr, arr.size, SAMPLE_RATE) != 0:
                raise RuntimeError(f"speech_request_set_audioに失敗: {self._last_error()}")
            language = self.request_options.get("language")
            if language:
                if self._lib.speech_request_set_string(req, _SPEECH_OPT_LANGUAGE, language.encode("utf-8")) != 0:
                    raise RuntimeError(f"speech_request_set_string(language)に失敗: {self._last_error()}")
            if glossary:
                keywords = format_keywords(glossary)
                if keywords:
                    if self._lib.speech_request_set_string(req, _SPEECH_OPT_KEYWORDS, keywords.encode("utf-8")) != 0:
                        raise RuntimeError(f"speech_request_set_string(keywords)に失敗: {self._last_error()}")
            if draft_provider is not None and hasattr(self._lib, "speech_request_set_draft_callback"):
                def _on_draft(_user_data):
                    text = draft_provider()
                    if not text:
                        return None
                    encoded = text.encode("utf-8")
                    buf = ctypes.create_string_buffer(encoded)
                    draft_keepalive.append(buf)
                    return ctypes.addressof(buf)

                callback_ref = _DRAFT_CALLBACK(_on_draft)
                if self._lib.speech_request_set_draft_callback(req, callback_ref, None) != 0:
                    raise RuntimeError(f"speech_request_set_draft_callbackに失敗: {self._last_error()}")
            if self._lib.speech_transcribe(req) != 0:
                raise RuntimeError(f"speech_transcribeに失敗: {self._last_error()}")
            res = self._lib.speech_request_result(req)
            if not res:
                raise RuntimeError(f"speech_request_resultがNULL: {self._last_error()}")
            text = self._lib.speech_result_text(res)
            return Transcription(text=text.decode("utf-8") if text else "")
        finally:
            self._lib.speech_request_free(req)

    def close(self) -> None:
        """読み込んだモデルを解放する。"""
        if self._model:
            self._lib.speech_model_free(self._model)
            self._model = ctypes.c_void_p()
