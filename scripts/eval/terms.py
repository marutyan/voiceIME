# `bench_engine.py`の2つの計測結果で、用語の正誤が入れ替わった語を並べる。
# 使い方（リポジトリの直下で）：python scripts/eval/terms.py <manifest> <ラベルA> <ラベルB>
import json, sys
M = sys.argv[1]
man = {json.loads(l)['id']: json.loads(l) for l in open(M)}
def load(n): return {json.loads(l)['id']: json.loads(l) for l in open(f'runs/engine-multiasr/{n}-e2e.jsonl')}
a, b = load(sys.argv[2]), load(sys.argv[3])
for i, m in man.items():
    for t in m.get('terms') or []:
        t = t if isinstance(t, str) else t.get('term') or t.get('surface')
        x, y = t in a[i]['hyp'], t in b[i]['hyp']
        if x != y: print(i, t, 'A○ B×' if x else 'A× B○')
