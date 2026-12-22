"""ASRやエンジン全体の出力を、ADLIB本体の採点（CER、用語の正答、Composite）にかける。

入力は`data/asr-kanaria-cohere/`の`adlib-<名前>.jsonl`（ASR単体、`hypothesis`）か`e2e-adlib-<名前>.jsonl`
（エンジン全体、`output`）。ADLIBが読む形（id、text）へ直し、採点の結果のJSONを`data/pubbench/adlib-results/`へ、
数値だけの一覧を`runs/public-bench/adlib-summary.json`へ書く。
採点コードはADLIB（github.com/holotherapper/adlib、commit 65266dd）を`data/pubbench/adlib-src`に置いて使う。

実行例（手元のMac、リポジトリの直下で）：
    uv run --no-project --with 'jiwer>=3,<4' --with numpy python -I scripts/eval/public-bench/score_adlib.py adlib-haas-q8 e2e-adlib-current
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
IN_DIR = REPO / "data/asr-kanaria-cohere"
ADLIB = REPO / "data/pubbench/adlib-src"
RESULTS = REPO / "data/pubbench/adlib-results"

RESULTS.mkdir(parents=True, exist_ok=True)
summary = {}
for name in sys.argv[1:]:
    rows = [json.loads(line) for line in open(IN_DIR / f"{name}.jsonl", encoding="utf-8")]
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as pred:
        for row in rows:
            pred.write(json.dumps({"id": row["id"], "text": row.get("output", row.get("hypothesis"))},
                                  ensure_ascii=False) + "\n")
    out = RESULTS / f"{name}.json"
    subprocess.run(
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ADLIB)!r}); "
         "from adlib.evaluate import main; main()",
         pred.name, "--test-cases", str(ADLIB / "domains/devterm/dataset/test_cases.jsonl"),
         "--model-name", name, "--output", str(out)],
        check=True, capture_output=True, text=True,
    )
    overall = json.loads(out.read_text())["overall"]
    summary[name] = {key: overall[key] for key in
                     ("cer", "term_accuracy", "exact_term_accuracy", "flexible_term_accuracy", "composite_score")}
    latencies = sorted(row.get("latency_s", row.get("total_latency_s")) for row in rows)
    summary[name]["latency_p50_s"] = latencies[len(latencies) // 2]
summary_path = REPO / "runs/public-bench/adlib-summary.json"
summary_path.parent.mkdir(parents=True, exist_ok=True)
summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1))
print("| 名前 | CER | 用語（全体） | 用語（英字のみ正解） | 用語（カタカナも正解） | Composite | 遅延 p50 |")
print("|---|---:|---:|---:|---:|---:|---:|")
for name, s in summary.items():
    print(f"| {name} | {s['cer']:.1%} | {s['term_accuracy']:.1%} | {s['exact_term_accuracy']:.1%} | "
          f"{s['flexible_term_accuracy']:.1%} | {s['composite_score']:.3f} | {s['latency_p50_s']:.2f}s |")
