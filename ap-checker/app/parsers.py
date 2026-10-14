"""Parsers for C9800 CLI output and Linux ping output. Pure functions.

C9800 formats are written from IOS-XE 17.x docs/memory and covered by fixtures in
tests/fixtures — VALIDATE against the real C9800-L-F-K9 during pre-stage (19–23 Oct)
and drop the real output into tests/fixtures if the columns differ.
"""
from __future__ import annotations

import re

_UNIT_S = {"year": 31536000, "month": 2592000, "week": 604800, "day": 86400,
           "hour": 3600, "minute": 60, "second": 1}
_UNIT_RANK = {u: i for i, u in enumerate(_UNIT_S)}
_DUR = re.compile(r"(\d+)\s+(year|month|week|day|hour|minute|second)s?\b", re.I)
_MAC = r"[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}"


def _split_durations(text: str) -> list[int]:
    """'1 day 2 hours 3 minutes 1 hour 5 seconds' -> [93780, 3605].
    A new duration starts when the unit stops getting smaller."""
    out, cur, last = [], 0, -1
    for num, unit in _DUR.findall(text):
        rank = _UNIT_RANK[unit.lower()]
        if rank <= last:
            out.append(cur)
            cur = 0
        cur += int(num) * _UNIT_S[unit.lower()]
        last = rank
    if last >= 0:
        out.append(cur)
    return out


def parse_ap_uptime(text: str) -> dict[str, dict]:
    """`show ap uptime` -> {ap_name: {uptime_s, join_uptime_s}}."""
    aps = {}
    row = re.compile(rf"^(\S+)\s+({_MAC})\s+({_MAC})\s+(.*)$", re.I)
    for line in text.splitlines():
        m = row.match(line.strip())
        if not m:
            continue
        d = _split_durations(m.group(4))
        if not d:
            continue
        aps[m.group(1)] = {"uptime_s": d[0], "join_uptime_s": d[1] if len(d) > 1 else None}
    return aps


def parse_client_summary(text: str) -> dict[str, int]:
    """`show wireless client summary` -> {ap_name: client_count}."""
    counts: dict[str, int] = {}
    row = re.compile(rf"^({_MAC})\s+(\S+)\s", re.I)
    for line in text.splitlines():
        m = row.match(line.strip())
        if m:
            counts[m.group(2)] = counts.get(m.group(2), 0) + 1
    return counts


def detect_events(prev: dict[str, dict], cur: dict[str, dict],
                  missing_type: str = "disjoin", back_type: str = "join", down: set = frozenset()) -> list[dict]:
    """Compare two poll snapshots {ap: {uptime_s, join_uptime_s}} -> fault/info events.
    missing_type/back_type: "disjoin"/"join" for a controller, "down"/"up" for ping.
    down: APs already reported missing — their return is logged even when prev is empty (one AP, down)."""
    ev = []
    for ap, p in prev.items():
        c = cur.get(ap)
        if c is None:
            ev.append({"ap_name": ap, "type": missing_type, "detail": "AP หายจาก monitor"})
        elif p.get("uptime_s") is not None and c.get("uptime_s") is not None and c["uptime_s"] < p["uptime_s"]:
            ev.append({"ap_name": ap, "type": "reboot",
                       "detail": f"uptime {p['uptime_s']}s → {c['uptime_s']}s"})
        elif (p.get("join_uptime_s") is not None and c.get("join_uptime_s") is not None
              and c["join_uptime_s"] < p["join_uptime_s"]):
            ev.append({"ap_name": ap, "type": "disjoin",
                       "detail": f"join uptime {p['join_uptime_s']}s → {c['join_uptime_s']}s (re-join)"})
    for ap in cur.keys() - prev.keys():
        if prev or ap in down:
            ev.append({"ap_name": ap, "type": back_type, "detail": "AP กลับมา / เข้ามาใหม่"})
    return ev


def parse_ping(text: str, interval_s: float, drop_gap_ms: float) -> dict:
    """Linux iputils `ping -n -i <interval>` output -> loss and longest gap.
    A gap is a run of missing icmp_seq; a run lasting >= drop_gap_ms counts as one drop."""
    # iputils prints "no answer yet" lines with -O; only count seqs that got a reply.
    replied = sorted({int(s) for s in re.findall(r"icmp_seq=(\d+)[^\n]*time=", text)})
    sent_m = re.search(r"(\d+) packets transmitted", text)
    sent = int(sent_m.group(1)) if sent_m else (replied[-1] if replied else 0)
    rtts = [float(x) for x in re.findall(r"time=([\d.]+) ms", text)]
    got = set(replied)
    gaps, run = [], 0
    for s in range(1, sent + 1):
        if s in got:
            if run:
                gaps.append(run)
            run = 0
        else:
            run += 1
    if run:
        gaps.append(run)
    gap_ms = [g * interval_s * 1000 for g in gaps]
    return {
        "sent": sent,
        "received": len(replied),
        "loss_pct": round(100 * (sent - len(replied)) / sent, 2) if sent else None,
        "max_gap_ms": max(gap_ms) if gap_ms else 0.0,
        "drops": sum(g >= drop_gap_ms for g in gap_ms),
        "rtt_max_ms": max(rtts) if rtts else None,
    }
