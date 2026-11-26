"""F7-shortで学習した整形モデルの最良・最終重みの形と有限性をCPUで検査する。F3bの audit_weights.py と同じ処理で、
重みの置き場所だけを ~/voiceime-work-f7short/formatter-models にする。検査の本体はF2の監査（audit_formatter_weights.py）を使う。"""
import json
import sys
from pathlib import Path

HOME = Path.home()
sys.path.insert(0, str(HOME / "voiceime-work-asrft/f2"))
from audit_formatter_weights import checkpoint  # noqa: E402

MODELS = HOME / "voiceime-work-f7short/formatter-models"


def main():
    """指定した各モデルの best と final を検査し、各モデルの checkpoint-audit.json に保存する。"""
    for name in sys.argv[1:]:
        directory = MODELS / name
        summary = json.loads((directory / "train_summary.json").read_text())
        assert not list(directory.glob("checkpoints/checkpoint-*"))
        best_shapes, best = checkpoint(directory / "best")
        final_shapes, final = checkpoint(directory / "final")
        assert best_shapes == final_shapes
        report = {"best_step": summary["best_step"], "best_eval_loss": summary["best_eval_loss"],
                  "last_step": summary["last_step"], "best": best, "final": final}
        (directory / "checkpoint-audit.json").write_text(json.dumps(report, indent=2) + "\n")
        print(name, "best step", summary["best_step"], best["elements"], "要素、非有限値", best["nonfinite"],
              "件、final", final["nonfinite"], "件", flush=True)


if __name__ == "__main__":
    main()
