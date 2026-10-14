"""AP monitors — one per project, set by `monitor` in project.json.

  type "c9800" : SSH `show` commands → uptime + join uptime + client count (Cisco only)
  type "ping"  : ICMP each AP's IP → down / up (any vendor, incl. a home AP); no client count
  type "none"  : nothing — #10 / client count come from manual entry

Read-only: nothing here changes device config.
"""
from __future__ import annotations

import os
import subprocess
import threading

from . import db
from .parsers import detect_events, parse_ap_uptime, parse_client_summary, parse_ping


class C9800Source:
    missing_type, back_type = "disjoin", "join"
    confirm_polls = 1          # the controller's AP table is authoritative

    def __init__(self, mon: dict, run_cmds=None):
        self.mon = mon
        self.run_cmds = run_cmds or self._ssh_run
        self.label = mon.get("host") or "?"

    def _ssh_run(self, cmds: list[str]) -> dict[str, str]:
        from netmiko import ConnectHandler  # lazy: tests don't need it

        dev = {"device_type": "cisco_xe", "host": self.mon["host"], "username": self.mon.get("username", ""),
               "password": os.environ.get(self.mon.get("password_env", "C9800_PASSWORD"), ""),
               "port": int(self.mon.get("port", 22)), "timeout": 20}
        with ConnectHandler(**dev) as c:
            return {cmd: c.send_command(cmd, read_timeout=60) for cmd in cmds}

    def fetch(self):
        out = self.run_cmds(["show ap uptime", "show wireless client summary"])
        aps = parse_ap_uptime(out["show ap uptime"])
        counts = parse_client_summary(out["show wireless client summary"])
        return aps, {ap: counts.get(ap, 0) for ap in aps}   # an AP with no clients is 0, not unknown


class PingSource:
    """AP down = no reply to any of 3 pings. Catches reboots longer than the poll interval
    (an AP reboot takes minutes), not sub-interval blips — those show up in the walk test."""
    missing_type, back_type = "down", "up"
    confirm_polls = 2          # one silent round is usually the monitor host waking from sleep, not the AP

    def __init__(self, mon: dict, ping=None):
        self.targets: dict[str, str] = mon.get("targets", {})
        self.ping = ping or self._ping
        self.label = ", ".join(self.targets.values())

    @staticmethod
    def _ping(ip: str) -> bool:
        return subprocess.run(["ping", "-n", "-c", "3", "-i", "0.3", "-W", "1", ip],
                              capture_output=True).returncode == 0

    def fetch(self):
        return {ap: {"uptime_s": None, "join_uptime_s": None} for ap, ip in self.targets.items() if self.ping(ip)}, {}


def make_source(mon: dict | None):
    mon = mon or {}
    if mon.get("type") == "c9800" and mon.get("host"):
        return C9800Source(mon)
    if mon.get("type") == "ping" and mon.get("targets"):
        return PingSource(mon)
    return None


class Poller:
    def __init__(self, conn, source, interval_s: int = 60):
        self.conn, self.source, self.interval_s = conn, source, interval_s
        # an AP reported missing after it was last seen is still down — don't report it again on restart
        seen = db.last_seen_per_ap(conn)
        self.down: set[str] = {e["ap_name"] for e in db.list_events(conn)
                               if e["type"] == source.missing_type and e["ts"] > seen.get(e["ap_name"], "")}
        self.prev: dict[str, dict] = {
            ap: {"uptime_s": s["uptime_s"], "join_uptime_s": s["join_uptime_s"]}
            for ap, s in db.last_snapshot_per_ap(conn).items() if ap not in self.down}
        self.misses: dict[str, int] = {}
        self.last_error: str | None = None
        self.last_ok: str | None = None
        self._stop = threading.Event()

    def poll_once(self) -> dict:
        ts = db.now()
        try:
            cur, clients = self.source.fetch()
        except Exception as e:  # network / auth — log, keep polling
            self.last_error = f"{ts} {type(e).__name__}: {e}"
            db.add_event(self.conn, {"ts": ts, "type": "poll_error", "detail": str(e)[:300]})
            return {"ok": False, "error": self.last_error}
        held = {}                                   # missing, but not for confirm_polls rounds yet
        for ap in self.prev.keys() - cur.keys():
            self.misses[ap] = self.misses.get(ap, 0) + 1
            if self.misses[ap] < self.source.confirm_polls:
                held[ap] = self.prev[ap]
        for ap in cur:
            self.misses.pop(ap, None)
        seen = {**cur, **held}
        for ev in detect_events(self.prev, seen, self.source.missing_type, self.source.back_type, self.down):
            db.add_event(self.conn, {**ev, "ts": ts})
        for ap, s in cur.items():
            db.add_snapshot(self.conn, ts, ap, s, clients.get(ap))
        self.down = (self.down | (self.prev.keys() - seen.keys())) - cur.keys()
        self.prev = seen
        self.last_ok, self.last_error = ts, None
        return {"ok": True, "aps": len(cur), "clients": clients}

    def loop(self):
        while not self._stop.is_set():
            self.poll_once()
            self._stop.wait(self.interval_s)

    def start(self):
        threading.Thread(target=self.loop, daemon=True, name="ap-monitor").start()

    def stop(self):
        self._stop.set()


def run_walk(target: str, duration_s: int, interval_s: float, drop_gap_ms: float) -> dict:
    """Ping the scanner from the container while someone walks it around the cell."""
    count = max(1, int(duration_s / interval_s))
    p = subprocess.run(["ping", "-n", "-i", str(interval_s), "-W", "1", "-c", str(count), target],
                       capture_output=True, text=True, timeout=duration_s + 30)
    res = parse_ping(p.stdout, interval_s, drop_gap_ms)
    if res["sent"] == 0:
        raise RuntimeError((p.stderr or p.stdout or "ping failed").strip()[:300])
    return res
