#!/usr/bin/env bash
# Progress monitor for the AWS exam explanation-authoring task.
# Usage: bash status.sh
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 - "$HERE" <<'EOF'
import json, os, sys, re
here = sys.argv[1]
exp = json.load(open(os.path.join(here, 'explanations.json')))
done = sum(1 for v in exp.values() if v)
total = 1018
nums = sorted(int(k) for k, v in exp.items() if v)
# highest contiguous question explained from Q1
contig = 0
for n in range(1, total + 1):
    if n in set(nums): contig = n
    else: break
print(f"explanations authored : {done}/{total}  ({done*100//total}%)  —  {total-done} remaining")
print(f"contiguous through    : Q{contig}")
# what's actually baked into the shipped HTML
canon = os.path.join(here, '..', 'AWS_SAA-C03_Practice_Exam.html')
src = open(canon, encoding='utf-8').read()
baked = src.count('"explanation":')
print(f"baked into HTML (live after next push): {baked}")
print(f"unmerged since last build: {max(0, done - baked)}")
EOF
