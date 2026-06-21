#!/usr/bin/env python3
"""Fold data/_batch.json (a {"<num>": "<text>"} dict) into explanations.json.
Then deletes _batch.json. Run merge.py afterwards to bake into index.html.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
ep = os.path.join(HERE, 'explanations.json')
bp = os.path.join(HERE, '_batch.json')

expl = json.load(open(ep, encoding='utf-8')) if os.path.exists(ep) else {}
batch = json.load(open(bp, encoding='utf-8'))
expl.update({str(k): v for k, v in batch.items()})
# keep numeric ordering for readable diffs
expl = {str(k): expl[str(k)] for k in sorted(int(x) for x in expl)}
json.dump(expl, open(ep, 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
os.remove(bp)
print(f'added {len(batch)}; total explained: {len(expl)}')
