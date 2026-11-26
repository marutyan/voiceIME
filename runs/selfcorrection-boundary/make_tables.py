"""scores.json と bootstrap.json から、記録に載せる比較表（Markdown）を書き出す（手元、標準ライブラリだけ）。

数値を手で書き写さないために使う。出力は標準出力。
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCORES = json.loads((HERE / "scores.json").read_text())["scores"]
BOOT = json.loads((HERE / "bootstrap.json").read_text())
MODELS = ("F3b-sub-soup01", "F4-sc-soup01", "F5-sc-s0", "F5-sc-s1", "F5-sc-soup01")
TYPE_NAMES = {"1": "1 語句の繰り返し", "2": "2 言いかけの放棄", "3": "3 合図の後に続行（置き換えなし）",
              "4": "4 フィラーに挟まれた言い直し", "5": "5 言い直しに見える並列", "6": "6 置き換えのある合図（今回追加）"}


def pct(x: float) -> str:
    """割合を百分率2桁で。"""
    return f"{100 * x:.2f}%"


def ci(key: str) -> str:
    """差と95%区間、良・悪の行数。"""
    b = BOOT[key]
    lo, hi = b["ci95"]
    sign = lambda v: f"{v:+.2f}".replace("+0.00", "0.00").replace("-0.00", "0.00")
    return f"{sign(b['diff_pt'])}（{sign(lo)}〜{sign(hi)}） | {b['better_worse_same'][0]}・{b['better_worse_same'][1]}"


def main() -> None:
    """3つの表を書き出す。"""
    print("| 集合 | 指標 | " + " | ".join(MODELS) + " |")
    print("| --- | --- |" + " ---: |" * len(MODELS))
    rows = [("val", "用語 /1,427", lambda s: f"{s['val']['terms_correct']:,}"),
            ("val", "CER", lambda s: pct(s["val"]["cer"])),
            ("val", "言い直し行CER（203行）", lambda s: pct(s["val"]["self_correction"]["cer"])),
            ("val", "箇条書き行CER（84行）", lambda s: pct(s["val"]["list"]["cer"])),
            ("val", "挿入", lambda s: str(s["val"]["unspoken_insertions"])),
            ("val-custom", "対象語 /999", lambda s: str(s["val-custom"]["target_correct"])),
            ("val-custom", "CER", lambda s: pct(s["val-custom"]["cer"])),
            ("add-custom", "対象語 /500", lambda s: str(s["add-custom"]["target_correct"])),
            ("add-custom", "CER", lambda s: pct(s["add-custom"]["cer"])),
            ("val-selfcorr 型1〜5", "CER（500行）", lambda s: pct(s["val-selfcorr"]["all"]["cer"])),
            ("val-selfcorr 型1〜5", "完全一致 /500", lambda s: str(s["val-selfcorr"]["all"]["exact"])),
            ("val-selfcorr 型6", "CER（100行）", lambda s: pct(s["val-selfcorr-t6"]["all"]["cer"])),
            ("val-selfcorr 型6", "完全一致 /100", lambda s: str(s["val-selfcorr-t6"]["all"]["exact"])),
            ("test-novel（評価専用）", "用語 /500", lambda s: str(s["test-novel"]["terms_correct"])),
            ("test-novel（評価専用）", "CER", lambda s: pct(s["test-novel"]["cer"])),
            ("test-novel（評価専用）", "言い直し行CER（111行）", lambda s: pct(s["test-novel"]["self_correction"]["cer"])),
            ("test-novel（評価専用）", "箇条書き行CER（50行）", lambda s: pct(s["test-novel"]["list"]["cer"])),
            ("test-novel（評価専用）", "挿入", lambda s: str(s["test-novel"]["unspoken_insertions"])),
            ("novel-custom（評価専用）", "対象語 /63", lambda s: str(s["novel-custom"]["target_correct"])),
            ("novel-custom（評価専用）", "CER", lambda s: pct(s["novel-custom"]["cer"]))]
    for split, metric, f in rows:
        print(f"| {split} | {metric} | " + " | ".join(f(SCORES[m]) for m in MODELS) + " |")
    print()
    print("| 型 | " + " | ".join(MODELS) + " |")
    print("| --- |" + " --- |" * len(MODELS))
    for t in "123456":
        cell = lambda s: (s["val-selfcorr-t6"]["all"] if t == "6" else s["val-selfcorr"][t])
        print(f"| {TYPE_NAMES[t]} | " + " | ".join(
            f"{pct(cell(SCORES[m])['cer'])} / {cell(SCORES[m])['exact']} / {cell(SCORES[m])['term_count_ok']}" for m in MODELS) + " |")
    print()
    groups = [("val/all", "val 全体"), ("val/self_correction", "val 言い直し行"), ("val/list", "val 箇条書き行"),
              ("val-custom/all", "val-custom"), ("add-custom/all", "add-custom"),
              ("val-selfcorr/all", "val-selfcorr 型1〜5"), *((f"val-selfcorr/type{t}", f"　型{t}") for t in "12345"),
              ("val-selfcorr-t6/all", "　型6（今回追加）"), ("val-selfcorr-1to6/all", "val-selfcorr 型1〜6（600行）"),
              ("test-novel/all", "test-novel 全体（評価専用）"), ("test-novel/self_correction", "test-novel 言い直し行（評価専用）"),
              ("test-novel/list", "test-novel 箇条書き行（評価専用）"), ("novel-custom/all", "novel-custom（評価専用）")]
    print("| 集合・区分 | F5-sc − F4-sc（平均どうし） | 良・悪 | F5-sc − F3b-sub | 良・悪 | 参考：F4-sc − F3b-sub | 良・悪 |")
    print("| --- | --- | ---: | --- | ---: | --- | ---: |")
    for key, name in groups:
        print(f"| {name} | {ci(f'F5-sc-soup01 - F4-sc-soup01/{key}')} | {ci(f'F5-sc-soup01 - F3b-sub-soup01/{key}')} | "
              f"{ci(f'F4-sc-soup01 - F3b-sub-soup01/{key}')} |")


if __name__ == "__main__":
    main()
