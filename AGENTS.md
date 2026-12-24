# voiceIME の作業規則

最初に`docs/STATUS.md`、次に必要な範囲だけ`docs/SPEC.md`を読む。

## 記録

- 自然言語の記録を増やさない。実験ごとのMarkdown、進捗の日誌、報告書のファイルを作らない。
- 現在の状態は`docs/STATUS.md`を上書きする。150行を超えない。古くなった記述は消す（経緯はGit履歴に残る）。
- 実験の結果は`docs/results.csv`へ1実験1行で足す。仮説を支持しない結果も同じように残す。条件の詳細は、実行したスクリプトとcommitで追えるようにする。
- 目標、評価の決まり、設計を変えるときは`docs/SPEC.md`を直す。評価の意味が変わる変更は、先に本人の承認を得る。
- セッションをまたぐメモは1つのファイルにまとめ、上書きする。`docs/`にある内容を写さない。

## 置き場所

- 図は`figures/<実験名>/<観点>/`、図の元データと生成コードは`figures/.work/<実験名>/<観点>/`だけに置く。
- 実験の出力は`runs/<実験名>/`へ書く（Git管理外）。再利用するコードは`scripts/`、`train/`、`datagen/`へ置く。
- 本人の録音と書き起こしは`data/`だけに置き、commitも共有の場所への送信もしない。
- 不採用の重みと途中の保存は、結果を`docs/results.csv`へ書いたら消す。残す必要がある重みは外部の保管場所へ移す。
- 担当ごとのworktreeとbranchは、統合したら同じ作業の中で外す。

置き場所の決まりは`tests/test_repo_layout.py`で確かめる。

## 確認

```bash
PYTHONPATH=src .venv/bin/python -m pytest tests -q
swift test --package-path app
```
