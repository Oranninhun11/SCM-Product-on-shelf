#!/bin/bash
# macOS: double-click → start AP Checker + this Mac's Wi-Fi agent, then open the web page.
# One notebook does both. Speed test still needs an iperf3 server on a WIRED machine
# (ตั้งค่าโปรเจกต์ → ทั่วไป → iperf3 server) — to this Mac itself it would be loopback.
cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
URL=http://localhost:8080
fail() { echo; echo "✗ $1"; echo "กด Enter เพื่อปิด"; read -r; exit 1; }

if ! docker info >/dev/null 2>&1; then
  echo "กำลังเปิด Docker Desktop…"
  open -a Docker || fail "ไม่พบ Docker Desktop"
  for _ in $(seq 1 90); do docker info >/dev/null 2>&1 && break; sleep 2; done
  docker info >/dev/null 2>&1 || fail "Docker ยังไม่พร้อม — รอสักครู่แล้วดับเบิลคลิกใหม่"
fi
[ -f .env ] || cp .env.example .env
docker compose up -d --build || fail "docker compose up ไม่สำเร็จ"
for _ in $(seq 1 30); do curl -fs "$URL/api/health" >/dev/null && break; sleep 1; done
curl -fs "$URL/api/health" >/dev/null || fail "AP Checker ไม่ตอบที่ $URL"

[ -n "$NO_BROWSER" ] || open "$URL"
echo
echo "AP Checker พร้อมแล้ว → $URL"
echo "หน้าต่างนี้คือตัววัด Wi-Fi ของ Mac เครื่องนี้ — เปิดทิ้งไว้ระหว่างทดสอบ (ปิด = หยุดวัด)"
echo "Mac จะไม่ sleep เองระหว่างนี้ (monitor AP ยังเก็บค่าต่อ) — แต่ห้ามพับจอ"
echo
exec caffeinate -is python3 agent/poc_agent.py --app "$URL"
