# Handoff — AP Checker (Wi-Fi POC test platform)
_Sessions: 2026-10-07 → 2026-10-08 · software-engineer mode_

> This is a **code project**, not an SCM presale customer, so the handoff lives here. It was moved out of
> `data/working/Siam_Aisin/Network replacement/poc-ap-checker/` on 8 Oct 2026. Full how-to is in
> `README.md`; this file is a state pointer, not an archive.

## Project + stage
A web platform for testing APs / Wi-Fi POCs against criteria agreed with the customer.
- **Docker** (FastAPI + SQLite) runs on localhost on a Mac and moves to Windows unchanged.
- An **agent** (`agent/poc_agent.py`, Python stdlib only) runs on the measuring notebook.
- Projects home → sidebar workspace → live RSSI gauge + "เริ่มทดสอบ" button → criteria scoring → Excel / PDF.

Stage: **built, verified on this Mac, running** (`docker compose ps` → `ap-checker`, `ap-checker-iperf3`).
**Not yet used in the field.**

## Projects shipped
| slug | what |
|---|---|
| `siam-aisin-fac5` | Real POC: 11 criteria + 5 ISE use cases from `data/working/Siam_Aisin/Network replacement/18_POC_Plan_FAC5_rev05.pptx` (S9 / S11). Monitor = c9800, host still blank |
| `home-lab` | Home rehearsal: same thresholds, without the 25-client and ISE items. Monitor = ping → `192.168.1.1` (Oran's router, placeholder) |

## How it got here
1. **7 Oct:** single-project tool for Siam Aisin.
2. **8 Oct:** multi-project, with typed criteria (`rssi_min`, `snr_min`, `radius`, `wall_loss`, `tput_min`, `clients_retry`, `walk`, `device_compat`, `stability`, `compare`). Added the ping monitor and the `home-lab` project.
3. **8 Oct:** Oran found it hard to use: "ไม่อยากแยก project ด้านบน · อยากเป็น platform แบบแอปตรวจ AP มาตรฐาน".
   - Rewrote the UI as an SPA (`app/static/app.js`), using the SCM design tokens and a vendored copy of Lucide.
   - The agent now connects to the web page and runs jobs it sends: `app/agents.py`, heartbeat every 1 s.
   - Settings are edited in the UI (`PUT /api/p/<slug>/config` → validate → `.bak`).

## Facts established (measured, not assumed)
- **Docker and the agent must be on different machines.** On the same machine iperf3 runs over loopback (1,442 Mbps, fake). The agent refuses both `localhost` and its own IP.
- **macOS Wi-Fi reads (21 Oct 2026):** the agent uses CoreWLAN via ctypes, about 6 ms per read with no bogus `0 dBm`, so the live gauge updates every second. `system_profiler` (0.7–5 s per read, bogus `0 dBm`) is only the fallback. A Mac is now fine as the field notebook. SSID/BSSID stay hidden without Location.
- **Speed endpoint on one Mac:** APCheck.exe in endpoint mode on a wired customer PC replaces `iperf3 -s`; the agent finds it by UDP broadcast.
- **Windows `netsh`** gives no noise floor, so SNR comes from the survey tool.
- **Docker Desktop port-forward** carries about 1.5 Gbps, which is enough for the 300 Mbps criterion.
- **This MacBook is 802.11ax**, not Wi-Fi 7. It's fine for rehearsal, not for the real throughput test.

## Open / to verify
- 🔴 **C9800 parsers have never seen a real 9800-L.** At Siam Aisin pre-stage (19–23 Oct), capture `show ap uptime` and `show wireless client summary` into `tests/fixtures/` and run the tests.
- 🟡 **Not yet tried at home on 2 machines**, which is Oran's next step. Also check the Windows `.bat` launcher and `start_agent.command` on a fresh Mac (Gatekeeper: right-click → Open).
- 🟡 Retry % and ISE are manual entry. No controller other than C9800 (Aruba / Ruckus / UniFi → use ping).
- ⚪ No login on :8080 — use on a test LAN only. Job history is in memory only; measurements persist.

## Next concrete step
Oran rehearses `home-lab` at home:
1. Docker on a wired machine.
2. Notebook runs `start_agent`.
3. Set the AP IP under ตั้งค่า → Monitor AP.

Then Siam Aisin pre-stage on 19–23 Oct.

## Run / test
```
docker compose up -d --build                         # → http://localhost:8080
.venv/bin/python -m pytest -q tests                  # 58 tests
```
`~/.poc_agent.json` on this Mac points to `http://localhost:8080` (left by testing). Use `--setup` to change it.

## Suggested skills
- `oran-software-engineer` for code changes here.
- `oran-presale` when it touches the Siam Aisin POC content.
