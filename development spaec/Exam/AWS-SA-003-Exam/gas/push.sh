#!/usr/bin/env bash
#
# push.sh — ship the current AWS_SAA-C03_Practice_Exam.html to the live GAS web app.
#
# Build patches applied to the served copy (canonical file stays browser-clean):
#   1. window.onerror red banner injected after <body> — sandboxed-iframe failures
#      otherwise render as a silent blank app.
#   2. `://` inside every inline <script> becomes `:\/\/` — GAS's HtmlService runs
#      inline JS through a NAIVE comment-stripper that treats `//` inside string
#      literals as a line comment and deletes to end-of-line. No-op today (the exam
#      data has no URLs) but protects future question edits.
#
# Then: clasp push, redeploy the SAME deployment id (stable /exec URL), and verify
# the ACTUAL SERVED bytes parse (fetch with clasp's token, decode the embed,
# node --check every script block).
#
# Usage:  bash push.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

DEPLOYMENT_ID="AKfycbzJiki3HLHK_yT8nocVrkj5t7vawBSmQm-TFFzsKMSIf6oKa9qpsa96dvPBB6fSoZxO"
EXEC_URL="https://script.google.com/a/macros/scmtechnologies.co.th/s/$DEPLOYMENT_ID/exec"

python3 - <<'EOF'
import io, re
s = io.open("../AWS_SAA-C03_Practice_Exam.html", encoding="utf-8").read()

banner = ('<script>window.onerror=function(m,src,l){var d=document.createElement("div");'
          'd.style.cssText="position:fixed;top:0;left:0;right:0;z-index:9999;background:#d64545;'
          'color:#fff;font:12px monospace;padding:8px 14px;white-space:pre-wrap";'
          'd.textContent="Script error: "+m+" (line "+l+")";'
          '(document.body||document.documentElement).appendChild(d);};</script>')
assert "<body>" in s
s = s.replace("<body>", "<body>\n" + banner, 1)

# escape :// inside every inline script (GAS comment-stripper safety)
s = re.sub(r'(<script>)(.*?)(</script>)',
           lambda m: m.group(1) + m.group(2).replace("://", ":\\/\\/") + m.group(3),
           s, flags=re.S)

io.open("index.html", "w", encoding="utf-8").write(s)
print("build patches applied:", len(s), "chars")
EOF

npx @google/clasp push -f
npx @google/clasp deploy -i "$DEPLOYMENT_ID" -d "update $(date '+%Y-%m-%d %H:%M')"

# ---- verify what GAS actually serves ----
python3 - "$EXEC_URL" <<'EOF'
import io, json, subprocess, sys
rc = json.load(io.open("/Users/oran.nin/.clasprc.json"))
d = rc.get("tokens", {}).get("default") or rc.get("token") or {}
tok = d.get("access_token")
assert tok, "no clasp token"
subprocess.run(["curl","-s","-L","-o","/tmp/awsexam_served.html",
                "-H","Authorization: Bearer "+tok, sys.argv[1]], check=True)
raw = io.open("/tmp/awsexam_served.html", encoding="utf-8", errors="replace").read()
key = "\\x22userHtml\\x22:\\x22"
start = raw.index(key) + len(key)
k = start
while True:
    k = raw.index("\\x22", k)
    if raw[k-1] != "\\":
        break
    k += 4
io.open("/tmp/awsexam_region.txt", "w", encoding="utf-8").write(raw[start:k])
EOF
node -e "
const fs=require('fs');
const region=fs.readFileSync('/tmp/awsexam_region.txt','utf8');
const value=JSON.parse('\"'+eval('\"'+region+'\"')+'\"');
console.log('served userHtml:', value.length, 'chars');
const blocks=[...value.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
if(blocks.length < 3) throw new Error('expected 3 script blocks, got '+blocks.length);
blocks.forEach((b,i)=>fs.writeFileSync('/tmp/awsexam_block'+i+'.js', b));
"
for f in /tmp/awsexam_block*.js; do node --check "$f"; done
echo "SERVED SCRIPT VERIFIED ✓"
echo "Live at: $EXEC_URL"
