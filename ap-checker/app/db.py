"""SQLite store — one file per project on the mounted /data volume (data/<slug>.sqlite),
so it survives rebuilds and moves to Windows by copying the folder."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS measurements (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, site INTEGER NOT NULL, phase TEXT NOT NULL, kind TEXT NOT NULL,
  label TEXT, rssi REAL, noise REAL, snr REAL, tput_mbps REAL, distance_m REAL,
  value REAL, ok INTEGER, source TEXT, note TEXT, extra TEXT
);
CREATE TABLE IF NOT EXISTS ap_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, ap_name TEXT NOT NULL, uptime_s INTEGER, join_uptime_s INTEGER, clients INTEGER
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, ap_name TEXT, type TEXT NOT NULL, detail TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""

MEAS_FIELDS = ("ts", "site", "phase", "kind", "label", "rssi", "noise", "snr", "tput_mbps",
               "distance_m", "value", "ok", "source", "note", "extra")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def connect(path: str) -> sqlite3.Connection:
    if path != ":memory:":
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    if "extra" in d:
        d["extra"] = json.loads(d["extra"]) if d["extra"] else {}
    if "ok" in d and d["ok"] is not None:
        d["ok"] = bool(d["ok"])
    return d


def add_measurement(conn, m: dict) -> int:
    m = {**m, "ts": m.get("ts") or now()}
    if isinstance(m.get("extra"), dict):
        m["extra"] = json.dumps(m["extra"], ensure_ascii=False)
    if m.get("ok") is not None:
        m["ok"] = int(bool(m["ok"]))
    with _lock:
        cur = conn.execute(
            f"INSERT INTO measurements ({','.join(MEAS_FIELDS)}) VALUES ({','.join('?' * len(MEAS_FIELDS))})",
            [m.get(f) for f in MEAS_FIELDS])
        conn.commit()
        return cur.lastrowid


def list_measurements(conn) -> list[dict]:
    return [_row(r) for r in conn.execute("SELECT * FROM measurements ORDER BY ts, id")]


def delete_measurement(conn, mid: int) -> bool:
    with _lock:
        n = conn.execute("DELETE FROM measurements WHERE id=?", (mid,)).rowcount
        conn.commit()
    return n > 0


def add_snapshot(conn, ts: str, ap: str, s: dict, clients: int | None):
    with _lock:
        conn.execute("INSERT INTO ap_snapshots (ts, ap_name, uptime_s, join_uptime_s, clients) VALUES (?,?,?,?,?)",
                     (ts, ap, s.get("uptime_s"), s.get("join_uptime_s"), clients))
        conn.commit()


def list_snapshots(conn, limit: int | None = None) -> list[dict]:
    q = "SELECT * FROM ap_snapshots ORDER BY id DESC" + (f" LIMIT {int(limit)}" if limit else "")
    return [_row(r) for r in conn.execute(q)][::-1]


def last_snapshot_per_ap(conn) -> dict[str, dict]:
    rows = conn.execute("""SELECT s.* FROM ap_snapshots s
        JOIN (SELECT ts FROM ap_snapshots ORDER BY id DESC LIMIT 1) last ON s.ts = last.ts""")
    return {r["ap_name"]: dict(r) for r in rows}


def last_seen_per_ap(conn) -> dict[str, str]:
    return {r["ap_name"]: r["ts"] for r in conn.execute("SELECT ap_name, MAX(ts) AS ts FROM ap_snapshots GROUP BY ap_name")}


def add_event(conn, e: dict) -> int:
    with _lock:
        cur = conn.execute("INSERT INTO events (ts, ap_name, type, detail) VALUES (?,?,?,?)",
                           (e.get("ts") or now(), e.get("ap_name"), e["type"], e.get("detail")))
        conn.commit()
        return cur.lastrowid


def list_events(conn) -> list[dict]:
    return [_row(r) for r in conn.execute("SELECT * FROM events ORDER BY id")]


def get_settings(conn) -> dict:
    return {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT * FROM settings")}


def put_settings(conn, values: dict):
    with _lock:
        for k, v in values.items():
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (k, json.dumps(v, ensure_ascii=False)))
        conn.commit()
