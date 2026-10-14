"""Connected measuring notebooks + the test jobs the web UI sends them.

Protocol (agent → server, every ~1 s):
  POST /api/agents/{id}/heartbeat {hostname, os, wifi, running}  →  {"job": <next queued job> | null}
  (heartbeats continue while a job runs; `running` = that job id, so a lost job is detected)
  POST /api/jobs/{job_id}/result  {ok, message, measurement_ids}

In memory only: a restart forgets agents (they re-register within a second) and job history,
never measurements — those are already in the project DB.
"""
from __future__ import annotations

import itertools
import threading
import time
from collections import deque

ONLINE_S = 15         # no heartbeat for this long → offline (a macOS Wi-Fi read alone takes 2–5 s)
JOB_LOST_S = 60      # silent this long → its jobs are lost (longer than ONLINE_S: iperf can starve heartbeats)
HISTORY = 90          # live readings kept per agent (~1.5 min at 1 Hz)

_lock = threading.Lock()
_ids = itertools.count(1)
AGENTS: dict[str, dict] = {}
JOBS: dict[int, dict] = {}


def heartbeat(aid: str, info: dict, now: float | None = None) -> dict | None:
    now = now or time.time()
    with _lock:
        a = AGENTS.setdefault(aid, {"id": aid, "history": deque(maxlen=HISTORY), "queue": deque()})
        a.update({"hostname": info.get("hostname") or aid, "os": info.get("os"), "last_seen": now,
                  "version": info.get("version")})
        w = info.get("wifi") or {}
        if w.get("rssi") is not None:
            a["wifi"], a["rssi_t"] = w, now
            a["history"].append({"t": now, "rssi": w["rssi"], "noise": w.get("noise")})
        elif w:  # a read without RSSI (macOS 0 dBm glitch): refresh channel/SSID, keep the last good RSSI
            a["wifi"] = {**a.get("wifi", {}), **{k: v for k, v in w.items() if k not in ("rssi", "noise")}}
        busy = a.get("busy")
        if busy and info.get("running") != busy:   # agent restarted mid-job → that job is lost
            JOBS[busy].update(status="error", message="agent ปิด / restart ระหว่างทดสอบ — สั่งใหม่", finished=now)
            a["busy"] = busy = None
        if busy:
            return None
        while a["queue"]:
            job = JOBS[a["queue"].popleft()]
            if job["status"] == "queued":
                job.update(status="running", started=now)
                a["busy"] = job["id"]
                return {k: job[k] for k in ("id", "project", "test", "params")}
    return None


def _expire_lost(now: float):
    """A notebook that slept / crashed mid-job never reports back — don't leave its jobs spinning.
    A late result still lands via finish_job (the measurements were saved anyway). Caller holds _lock."""
    for a in AGENTS.values():
        if now - a.get("last_seen", 0) < JOB_LOST_S:
            continue
        for jid in [j for j in (a.get("busy"), *a["queue"]) if j]:
            if JOBS[jid]["status"] in ("queued", "running"):
                JOBS[jid].update(status="error", message="notebook หลุดการเชื่อมต่อ — สั่งใหม่เมื่อกลับมาออนไลน์", finished=now)
        a["busy"] = None
        a["queue"].clear()


def list_agents(now: float | None = None) -> list[dict]:
    now = now or time.time()
    with _lock:
        _expire_lost(now)
        return [{"id": a["id"], "hostname": a.get("hostname"), "os": a.get("os"),
                 "online": now - a.get("last_seen", 0) < ONLINE_S, "last_seen": a.get("last_seen"),
                 "wifi": a.get("wifi"), "rssi_age": round(now - a["rssi_t"]) if a.get("rssi_t") else None,
                 "busy": a.get("busy"), "queued": len(a["queue"]),
                 "history": [h["rssi"] for h in a["history"]]}
                for a in sorted(AGENTS.values(), key=lambda a: -a.get("last_seen", 0))]


def create_job(project: str, aid: str, test: str, params: dict, now: float | None = None) -> dict:
    with _lock:
        a = AGENTS.get(aid)
        if not a:
            raise KeyError(aid)
        job = {"id": next(_ids), "project": project, "agent": aid, "hostname": a.get("hostname"),
               "test": test, "params": params, "status": "queued", "created": now or time.time(),
               "message": "", "measurement_ids": []}
        JOBS[job["id"]] = job
        a["queue"].append(job["id"])
        return job


def finish_job(jid: int, ok: bool, message: str, measurement_ids: list[int], now: float | None = None) -> dict:
    with _lock:
        job = JOBS[jid]
        job.update(status="done" if ok else "error", message=message, measurement_ids=measurement_ids,
                   finished=now or time.time())
        a = AGENTS.get(job["agent"])
        if a and a.get("busy") == jid:
            a["busy"] = None
        return job


def jobs_for(project: str, limit: int = 30, now: float | None = None) -> list[dict]:
    with _lock:
        _expire_lost(now or time.time())
        js = [j for j in JOBS.values() if j["project"] == project]
    return sorted(js, key=lambda j: -j["id"])[:limit]


def reset():
    with _lock:
        AGENTS.clear()
        JOBS.clear()
