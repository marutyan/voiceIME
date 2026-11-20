"""認識エンジンをCLIから起動する。"""

from __future__ import annotations

import argparse
import logging
import sys
from contextlib import redirect_stdout
from pathlib import Path

from voiceime.asr.systems import GLOSSARY_BACKENDS, MODELS, build_transcriber
from voiceime.engine import RecognitionEngine
from voiceime.formatter.glossary import load_glossary


def _arguments() -> argparse.Namespace:
    """エンジン起動に必要なASR、整形器、用語集、履歴の引数を読む。"""
    parser = argparse.ArgumentParser(description="JSON Linesで音声区間を認識し整形する")
    parser.add_argument("--asr", required=True, choices=sorted(MODELS), help="`voiceime.asr.systems.MODELS`の名前")
    parser.add_argument("--formatter", required=True, help="MLXの重みのパス、rules、またはnone")
    parser.add_argument("--glossary", required=True, type=Path, help="用語集JSONLまたはJSON配列")
    parser.add_argument("--history", required=True, type=Path, help="履歴を書き足すJSONL")
    parser.add_argument(
        "--asr-hint-mode",
        choices=("none", "static", "two-pass"),
        default="two-pass",
        help="ASR用語ヒントを使わない、用語集から固定で選ぶ、初回認識後に選び直す",
    )
    return parser.parse_args()


def main() -> None:
    """選択された既存モデルを読み込み、ready後に標準入出力でプロトコルを処理する。"""
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s: %(message)s")
    args = _arguments()
    spec = MODELS[args.asr]
    if spec.backend == "whisperkit":
        raise SystemExit(
            "WhisperKitは既存実装が一括manifest用のため、"
            "区間単位のTranscriberとしては使えません"
        )

    try:
        glossary = load_glossary(args.glossary)
        with redirect_stdout(sys.stderr):
            transcriber = build_transcriber(spec, "greedy")
            formatter_kind = "rules" if args.formatter == "rules" else "none" if args.formatter == "none" else "model"
            formatter = None
            formatter_name = args.formatter
            if formatter_kind == "model":
                from voiceime.formatter.engine import MlxFormatter

                formatter = MlxFormatter(args.formatter, use_prefix_cache=True)
                formatter_name = Path(args.formatter).name
        engine = RecognitionEngine(
            transcriber=transcriber,
            glossary=glossary,
            formatter_kind=formatter_kind,
            formatter=formatter,
            history_path=args.history,
            asr_name=args.asr,
            formatter_name=formatter_name,
            asr_accepts_glossary=spec.backend in GLOSSARY_BACKENDS,
            asr_hint_mode=args.asr_hint_mode,
            asr_hint_format="surface-reading" if spec.backend == "speechcpp" else "surface",
        )
        engine.serve(sys.stdin, sys.stdout)
    except Exception as error:
        logging.exception("認識エンジンを起動できませんでした")
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
