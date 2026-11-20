"""評価指標の正規化、集計、境界条件を手計算の値で確認する。"""

from voiceime.eval.metrics import (
    calculate_cer,
    calculate_term_accuracy,
    count_fillers,
    count_residual_fillers,
    normalize_for_cer,
    summarize_latency,
)


def test_normalize_nfkc_case_punctuation_symbol_and_space() -> None:
    """全角英数字をASCII化し、句読点・記号・空白を除く。"""
    assert normalize_for_cer("ＰｙＴｏｒｃｈ！ ABC，漢字 + １２３　") == "pytorchabc漢字123"


def test_cer_is_micro_averaged_across_japanese_and_english() -> None:
    """各発話を平均せず、正解文字数5に対する誤り1で集計する。"""
    result = calculate_cer(["ＡＢＣ！", "話す"], ["abc?", "話"])

    assert result == {
        "edit_errors": 1,
        "reference_characters": 5,
        "rate": 0.2,
    }


def test_term_accuracy_counts_repeated_reference_terms_by_occurrence() -> None:
    """正解に2回あるDatasetを出力が1回だけ含むため、1回分だけ数える。"""
    result = calculate_term_accuracy(
        ["PyTorch", "Dataset", "Dataset"],
        [
            {"surface": "PyTorch", "reading": "パイトーチ"},
            {"surface": "Dataset", "reading": "データセット"},
        ],
        "パイトーチ Dataset",
    )

    assert result == {
        "correct": 1,
        "total": 3,
        "accuracy": 1 / 3,
        "loose_correct": 2,
        "loose_accuracy": 2 / 3,
    }


def test_filler_count_avoids_overlap_and_english_substrings() -> None:
    """長い日本語語形を優先し、英語語形を部分一致で数えない。"""
    counts = count_fillers("えーと、えー、UH like uh summer")

    assert counts["えーと"] == 1
    assert counts["えー"] == 1
    assert counts["uh"] == 2
    assert "like" not in counts


def test_residual_fillers_subtracts_correct_text_occurrences() -> None:
    """正解文の「その」「まあ」は残存扱いせず、余分な3語だけ数える。"""
    assert count_residual_fillers(
        "その理由はまあ良い。", "その理由はまあ、まあ、えーと、その"
    ) == 3


def test_latency_summary_uses_median_and_linear_p90() -> None:
    """1〜5秒の5値なら中央値3秒、線形補間p90は4.6秒になる。"""
    assert summarize_latency([1, 2, 3, 4, 5]) == {
        "count": 5,
        "median_s": 3.0,
        "p90_s": 4.6,
    }


def test_empty_reference_and_empty_latency_are_reported_as_undefined() -> None:
    """CERと率の分母が0の場合、数値でなく未定義として扱う。"""
    assert calculate_cer(["。"], [""]) == {
        "edit_errors": 0,
        "reference_characters": 0,
        "rate": None,
    }
    assert summarize_latency([]) == {
        "count": 0,
        "median_s": None,
        "p90_s": None,
    }
