#!/usr/bin/env python3
"""Print the next N questions that still need an explanation, as compact text.
Usage: python3 next.py [N]   (default N=30)
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
qs = json.load(open(os.path.join(HERE, 'questions.json'), encoding='utf-8'))
ep = os.path.join(HERE, 'explanations.json')
expl = json.load(open(ep, encoding='utf-8')) if os.path.exists(ep) else {}

N = int(sys.argv[1]) if len(sys.argv) > 1 else 30
done = sum(1 for q in qs if str(q['num']) in expl and expl[str(q['num'])])
print(f'# progress: {done}/{len(qs)} explained\n')
shown = 0
for q in qs:
    if str(q['num']) in expl and expl[str(q['num'])]:
        continue
    print(f"### Q{q['num']}  (answer: {q['answer']})")
    print(q['question'])
    for k in q['order']:
        print(f"  {k}. {q['choices'][k]}")
    print()
    shown += 1
    if shown >= N:
        break
if shown == 0:
    print('# ALL DONE')
