import json,sys
from rapidfuzz.distance import Levenshtein as L
M='/private/tmp/claude-501/-Users-marutyan-PrivateDev-voiceIME/3732b70c-6c15-4d0c-9def-cf3935cef9e5/scratchpad/devuser-scripted-after.jsonl'
man={json.loads(l)['id']:json.loads(l) for l in open(M)}
def load(n): return {json.loads(l)['id']:json.loads(l) for l in open(f'runs/engine-multiasr/{n}-e2e.jsonl')}
a=load(sys.argv[1]); b=load(sys.argv[2])
r0=next(iter(a.values()))
k=[x for x in ('hyp',) if x in r0][0]
rows=[]
for i,m in man.items():
    t=m.get('target_text') or m.get('text')
    da=L.distance(a[i][k],t); db=L.distance(b[i][k],t)
    rows.append((da-db,i,t,a[i][k],b[i][k]))
rows.sort(reverse=True)
for d,i,t,x,y in rows[:int(sys.argv[3])]:
    print(d,i,'\n T:',t,'\n A:',x,'\n B:',y)
print('worse',sum(r[0]>0 for r in rows),'better',sum(r[0]<0 for r in rows))
