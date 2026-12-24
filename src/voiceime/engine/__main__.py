"""認識エンジンをCLIから起動する。"""

from __future__ import annotations

import argparse
import logging
import sys
from contextlib import redirect_stdout
from pathlib import Path

from voiceime.asr.systems import GLOSSARY_BACKENDS, MODELS, asr_hint_format, build_transcriber
from voiceime.asr.two_pass import TWO_PASS_POLICIES
from voiceime.engine import FORMATTER_INPUTS, RecognitionEngine
from voiceime.engine.corrections import UTTERANCES_AUDIO_DIR_NAME
from voiceime.formatter.glossary import DEFAULT_MIN_SCORE, GlossaryEntry, load_glossary, load_term_list


# リポジトリの最上位。既定のモデルと用語集の置き場所を決めるために使う。
REPO_ROOT = Path(__file__).resolve().parents[3]
# アプリの設定と履歴の置き場所（`docs/engine-protocol.md`の「設定と保存先」）。
APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "voiceIME"
# アプリが引数なしでエンジンを起動したときに使う既定値。採用中のASRと整形LLMをここだけで決める。
DEFAULT_ASR = "haas-ja-v1.0-speechcpp-q8_0"
# 整形LLMへ渡す用語一覧の既定の上限。24語から12語へ絞ると、本人録音real1-4の用語171/220・訂正77件の一致24件を保ったまま
# CERが改善し（real1-4: 4.91%→4.81%）、整形の遅延が縮んだ（2026-12-14）。
DEFAULT_FORMATTER_MAX_GLOSSARY = 12

# 初回認識と並行に動かす補助ASR。整形LLMが3つの認識結果を受け取る形式（d）の入力に必要。
# Qwen3-ASR 0.6BからCohere Transcribe 2.0へ替えると、訂正74件で本人の直した文との一致が6→17件、
# 本人録音real1〜4の用語が168→170/220になった（2026-12-12、本人の決定。
# `docs/results.csv`の`2026-12-12-asr-kanaria-cohere`）。遅延の中央値は先読みなしで+0.14秒。
DEFAULT_AUX_ASR = "cohere-transcribe-2.0-speechcpp-q8_0"
# 整形モデル。F10-keep-soup01 と、直前の文脈の欄を付けて学習した F13-ctx-p05-soup01 の 2：1 の平均。
# 文脈を渡さない使い方で、直前の F1011-w33 より訂正74件の一致が19→22件、本人録音 real1〜4 のCERが5.60→4.91%、
# 合成の評価14集合は差なし（2026-12-13。`docs/results.csv`の`2026-12-13-f13-context`）。
DEFAULT_FORMATTER = (
    REPO_ROOT / "models" / "formatter" / "f1013-w33" / "mlx-4bit"
)
DEFAULT_HISTORY = APP_SUPPORT_DIR / "history.jsonl"
# 既定の辞書一覧で起動したときだけ除く語（1行1語）。本人の頻用語と取り違えた既存の語（DETR→DeiT、SAM→SAML、
# DETR→Netron）で、本人の録音と使用履歴に出てこなかったもの（2026-12-05、本人の決定）。学習用の辞書は書き換えない。
DEFAULT_EXCLUDED_TERMS = REPO_ROOT / "data" / "text" / "glossary-default-excluded.txt"
# 本人用の辞書と、直前の出力の訂正の記録・音声を置く場所（gitの管理外）。
USER_DATA_DIR = REPO_ROOT / "data" / "user"
# 読みか表記が認識文と完全に一致したときだけ整形の候補に足す、大きな用語集（約3.1万語）と、そこから除く語。
# ふだんの辞書のようにあいまい照合やASRのヒントには使わない。Git管理外なので、無ければ足さずに動く。
DEFAULT_EXACT_GLOSSARY = REPO_ROOT / "data" / "text" / "glossary-v2.jsonl"
EXACT_GLOSSARY_EXCLUDED_TERMS = REPO_ROOT / "data" / "text" / "glossary-v2-excluded.txt"
# 評価スクリプトは履歴を別の場所へ向けて起動するため、その音声が本人用フォルダへ混ざらないよう、
# 発話音声は`--history`を指定しないアプリ起動時だけ本人用フォルダへ保存する。
DEFAULT_UTTERANCE_AUDIO_DIR = USER_DATA_DIR / UTTERANCES_AUDIO_DIR_NAME


def _default_glossaries() -> list[Path]:
    """学習用の用語集に、追加の用語集と、存在する本人用の用語集（リポジトリとアプリの置き場所）を足した一覧を返す。"""
    candidates = [
        REPO_ROOT / "data" / "text" / "glossary.jsonl",
        # 深層学習・コンピュータビジョンの研究と実装の語。学習材料には無く、用語のヒントとしてだけ使う。
        REPO_ROOT / "data" / "text" / "glossary-cv.jsonl",
        USER_DATA_DIR / "glossary.jsonl",
        # 本人がふだん使うAI製品名・深層学習・CVの36語と、本人に確認した読み。正式評価（A+）と同じ順で最後に足す。
        REPO_ROOT / "data" / "text" / "glossary-frequent.jsonl",
        # 本人がよく口にするモデル名・エージェント名（2026-12-12、本人の依頼）。評価に使う36語のファイルとは分ける。
        REPO_ROOT / "data" / "text" / "glossary-models.jsonl",
        APP_SUPPORT_DIR / "glossary.jsonl",
    ]
    return [path for path in candidates if path.exists()]


def _arguments() -> argparse.Namespace:
    """エンジン起動に必要なASR、整形器、用語集、履歴の引数を読む。省略時は採用中の既定値を使う。"""
    parser = argparse.ArgumentParser(description="JSON Linesで音声区間を認識し整形する")
    parser.add_argument(
        "--asr", default=DEFAULT_ASR, choices=sorted(MODELS), help="`voiceime.asr.systems.MODELS`の名前"
    )
    parser.add_argument(
        "--aux-asr",
        default=DEFAULT_AUX_ASR,
        choices=[*sorted(MODELS), "none"],
        help="初回認識と並行に動かして用語選択の手掛かりを補う補助ASR（`voiceime.asr.systems.MODELS`の名前。noneで無効）",
    )
    parser.add_argument(
        "--formatter-input",
        default="d",
        choices=FORMATTER_INPUTS,
        help="整形LLMへ渡す入力の形式。text: 採否後の1文 / d: 1回目・採否後・補助ASRの3つ（`--aux-asr`が必要）",
    )
    parser.add_argument(
        "--formatter-max-glossary",
        type=int,
        default=DEFAULT_FORMATTER_MAX_GLOSSARY,
        help="整形LLMへ渡す用語一覧の上限件数",
    )
    parser.add_argument(
        "--formatter", default=str(DEFAULT_FORMATTER), help="MLXの重みのパス、rules、またはnone"
    )
    parser.add_argument(
        "--glossary",
        nargs="+",
        type=Path,
        default=None,
        help="用語集JSONLまたはJSON配列（複数可。省略時は学習用と存在する本人用の用語集）",
    )
    parser.add_argument(
        "--exclude-terms",
        type=Path,
        default=None,
        help="用語集から除く用語の一覧ファイル（1行1語）。ASRのヒントにも整形の参考にも渡さない",
    )
    parser.add_argument(
        "--exact-glossary",
        default=None,
        help="読みか表記が完全に一致したときだけ整形の候補に足す大きな用語集のJSONL（noneで使わない。"
        "省略時は、既定の用語集で起動し、かつ第2版の用語集があるときだけそれを使う）",
    )
    parser.add_argument(
        "--glossary-alt-readings",
        nargs="+",
        type=Path,
        help="用語選択の照合専用の追加読みJSONL（複数可、指定の順に足す）。省略時は元の用語集の読みを使う",
    )
    parser.add_argument(
        "--glossary-fuzzy-alt-readings",
        action="store_true",
        help="照合専用の追加読みも通常の読みと同じあいまい照合にする（省略時は完全一致だけ）",
    )
    parser.add_argument(
        "--glossary-min-score",
        type=float,
        default=DEFAULT_MIN_SCORE,
        help="用語選択の一致率（0〜100）の下限。整形の一覧とASRのヒントの両方に効く",
    )
    parser.add_argument("--history", default=None, type=Path, help="履歴を書き足すJSONL")
    parser.add_argument(
        "--utterance-audio-dir",
        default=None,
        metavar="DIR",
        help="発話音声の保存先。noneで保存しない（--history指定時は省略すると保存しない）",
    )
    parser.add_argument(
        "--asr-hint-mode",
        choices=("none", "static", "two-pass"),
        default="two-pass",
        help="ASR用語ヒントを使わない、用語集から固定で選ぶ、初回認識後に選び直す",
    )
    parser.add_argument(
        "--two-pass-policy",
        choices=TWO_PASS_POLICIES,
        default="segment-merge",
        help="always、読みが近い場合だけ再認識する、読みの類似度が下がれば初回を採る、読みと対応するヒント語だけ区間ごとに採る",
    )
    parser.add_argument(
        "--expand-abbreviation-readings",
        action="store_true",
        help="英字略語と数字を含む用語の一字読みを用語集へ補う",
    )
    parser.add_argument(
        "--context-utterances",
        type=int,
        # 既定は使わない。直前の発話の語を候補選びで優先しても、本人録音・訂正74件・一般会話のどれでも
        # 出力がほぼ変わらなかった（2026-12-13、`docs/results.csv`の`2026-12-12-asr-kanaria-cohere`）。
        # 整形モデルに文脈を渡して学習し直す段（2段目）で使うため、仕組みは残す。
        default=0,
        help="同じアプリへの直近の発話を何件まで文脈に使い、その中の辞書の語を優先するか（0で使わない）",
    )
    parser.add_argument(
        "--context-minutes",
        type=float,
        default=10.0,
        help="文脈に使う直近の発話の経過時間の上限（分）",
    )
    parser.add_argument(
        "--formatter-context",
        type=int,
        # 既定は渡さない。文脈の欄を付けて学習したモデルを混ぜた今の既定でも、3件渡すと訂正74件の一致が22→17件に下がった
        # （2026-12-13。`docs/results.csv`の`2026-12-13-f13-context`）。
        default=0,
        help="同じアプリへの直近の発話を何件まで、入力欄のカーソルより前の文と合わせて整形モデルへ文脈として渡すか"
        "（0で渡さない。--formatter-input dのときだけ効く。経過時間の上限は--context-minutesと共有）",
    )
    parser.add_argument(
        "--speculate",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="発話後の短い無音で届く推測認識（speculate）を先に実行する（--no-speculateで無効）",
    )
    parser.add_argument(
        "--prewarm",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="しばらく使わなかった後の復帰または録音開始で、モデルのメモリを読み戻す（--no-prewarmで無効）",
    )
    args = parser.parse_args()
    if args.context_utterances < 0:
        parser.error("--context-utterancesは0以上で指定してください")
    if args.context_minutes < 0:
        parser.error("--context-minutesは0以上で指定してください")
    if args.formatter_context < 0:
        parser.error("--formatter-contextは0以上で指定してください")
    history_was_specified = args.history is not None
    if args.history is None:
        args.history = DEFAULT_HISTORY
    if args.utterance_audio_dir is None:
        args.utterance_audio_dir = None if history_was_specified else DEFAULT_UTTERANCE_AUDIO_DIR
    elif args.utterance_audio_dir == "none":
        args.utterance_audio_dir = None
    else:
        args.utterance_audio_dir = Path(args.utterance_audio_dir)
    if args.aux_asr == "none":
        # 補助ASRが無いと3入力の形式は作れないので、採否後の1文だけを渡す形式へ戻す。
        args.aux_asr = None
        args.formatter_input = "text"
    # 辞書を読み直すときも同じ決め方をするため、既定の一覧を使ったかを残す。
    args.glossary_is_default = args.glossary is None
    if args.glossary is None:
        args.glossary = _default_glossaries()
    if not args.glossary:
        parser.error("用語集が見つかりません。--glossaryで指定してください")
    args.history.parent.mkdir(parents=True, exist_ok=True)
    return args


def _excluded_terms(args: argparse.Namespace) -> set[str]:
    """指定された除外語か、既定の一覧で起動したときの既定の除外語を返す。"""
    if args.exclude_terms:
        return load_term_list(args.exclude_terms)
    if args.glossary_is_default and DEFAULT_EXCLUDED_TERMS.exists():
        return load_term_list(DEFAULT_EXCLUDED_TERMS)
    return set()


def _load_exact_terms(args: argparse.Namespace) -> list[GlossaryEntry]:
    """完全一致だけに使う大きな用語集を読む。ふだんの辞書から除いた語は、こちらからも候補に戻さない。"""
    path = args.exact_glossary
    if path is None and args.glossary_is_default and DEFAULT_EXACT_GLOSSARY.exists():
        path = DEFAULT_EXACT_GLOSSARY
    if path in (None, "none"):
        return []
    return load_glossary(path, exclude_terms=_excluded_terms(args) | load_term_list(EXACT_GLOSSARY_EXCLUDED_TERMS))


def _load_glossary(args: argparse.Namespace) -> tuple[list[GlossaryEntry], list[Path]]:
    """起動時と訂正後の読み直しで同じ引数を使って辞書を読み、辞書と読んだファイルの一覧を返す。

    既定の一覧を使う場合は、その時点で存在するファイルを選び直す。訂正で本人用の辞書を新しく作った場合も読むため。
    """
    paths = _default_glossaries() if args.glossary_is_default else list(args.glossary)
    glossary = load_glossary(
        *paths,
        exclude_terms=_excluded_terms(args),
        expand_abbreviation_readings=args.expand_abbreviation_readings,
        alt_readings_path=args.glossary_alt_readings,
    )
    return glossary, paths


def main() -> None:
    """選択された既存モデルを読み込み、ready後に標準入出力でプロトコルを処理する。"""
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s: %(message)s")
    args = _arguments()
    spec = MODELS[args.asr]
    transcriber = None
    aux_transcriber = None
    engine = None
    try:
        glossary, glossary_files = _load_glossary(args)
        with redirect_stdout(sys.stderr):
            transcriber = build_transcriber(spec, "greedy")
            aux_transcriber = (
                build_transcriber(MODELS[args.aux_asr], "greedy")
                if args.aux_asr
                else None
            )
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
            utterance_audio_dir=args.utterance_audio_dir,
            asr_name=args.asr,
            formatter_name=formatter_name,
            asr_accepts_glossary=spec.backend in GLOSSARY_BACKENDS,
            asr_hint_mode=args.asr_hint_mode,
            asr_hint_format=asr_hint_format(spec),
            two_pass_policy=args.two_pass_policy,
            aux_transcriber=aux_transcriber,
            formatter_input=args.formatter_input,
            formatter_max_glossary=args.formatter_max_glossary,
            glossary_min_score=args.glossary_min_score,
            fuzzy_alt_readings=args.glossary_fuzzy_alt_readings,
            enable_speculation=args.speculate,
            enable_prewarm=args.prewarm,
            # speech.cppのASRはMLXを使わないので、MLXの整形モデルと同時に読み戻せる。
            parallel_formatter_prewarm=all(
                MODELS[name].backend.startswith("speechcpp") for name in (args.asr, args.aux_asr) if name
            ),
            context_utterances=args.context_utterances,
            context_minutes=args.context_minutes,
            formatter_context=args.formatter_context,
            glossary_files=glossary_files,
            glossary_loader=lambda: _load_glossary(args),
            user_data_dir=USER_DATA_DIR,
            exact_terms=_load_exact_terms(args),
        )
        engine.serve(sys.stdin, sys.stdout)
    except Exception as error:
        if engine is None:
            for target in (transcriber, aux_transcriber):
                close_transcriber = getattr(target, "close", None)
                if callable(close_transcriber):
                    try:
                        close_transcriber()
                    except Exception:
                        pass
        logging.exception("認識エンジンを起動できませんでした")
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
