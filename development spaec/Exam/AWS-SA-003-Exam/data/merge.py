#!/usr/bin/env python3
"""Inject data/explanations.json into the QUESTIONS array in gas/index.html.

explanations.json: { "<num>": "<explanation text>", ... }
Idempotent: re-running overwrites the explanation field from the JSON each time.
Keeps the single-line compact QUESTIONS format the app ships with.
"""
import json, re, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Canonical browser-clean source of truth; push.sh rebuilds gas/index.html from it.
INDEX = os.path.join(HERE, '..', 'AWS_SAA-C03_Practice_Exam.html')
EXPL = os.path.join(HERE, 'explanations.json')

def main():
    expl = json.load(open(EXPL, encoding='utf-8')) if os.path.exists(EXPL) else {}
    src = open(INDEX, encoding='utf-8').read()
    m = re.search(r'(const QUESTIONS\s*=\s*)(\[.*?\])(;)', src, re.S)
    if not m:
        sys.exit('ERROR: QUESTIONS array not found in index.html')
    arr = json.loads(m.group(2))
    n = 0
    for q in arr:
        key = str(q['num'])
        if key in expl and expl[key]:
            q['explanation'] = expl[key]
            n += 1
        elif 'explanation' in q:
            del q['explanation']  # keep file clean if an entry was removed
    new_json = json.dumps(arr, ensure_ascii=False, separators=(',', ':'))
    out = src[:m.start()] + m.group(1) + new_json + m.group(3) + src[m.end():]
    open(INDEX, 'w', encoding='utf-8').write(out)
    print(f'merged {n}/{len(arr)} explanations into index.html')

if __name__ == '__main__':
    main()
