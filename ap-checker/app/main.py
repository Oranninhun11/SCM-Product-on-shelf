"""POC AP Checker — FastAPI app. Run: uvicorn app.main:app --host 0.0.0.0 --port 8080

All project data lives under /api/p/{slug}/… so projects never see each other's results.
"""
from __future__ import annotations

import io
import re
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import agents, db, projects
from .evaluate import evaluate, validate
from .export import build_xlsx
from .poller import run_walk

ROOT = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_app):
    projects.start_all()
    yield


app = FastAPI(title="POC AP Checker", lifespan=lifespan)


@app.middleware("http")
async def _revalidate_ui(request: Request, call_next):
    """UI files change with every update — make browsers re-check (ETag) instead of showing a stale page."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.exception_handler(projects.NotFound)
def _nf(_req: Request, e: projects.NotFound):
    return JSONResponse({"detail": f"ไม่มี project '{e}'"}, status_code=404)


def cfg_ok(slug: str) -> dict:
    cfg = projects.load(slug)
    errs = validate(cfg)
    if errs:
        raise HTTPException(422, "project.json มีปัญหา: " + " · ".join(errs))
    return cfg


def ap_site(slug: str) -> dict[str, int]:
    return {k: int(v) for k, v in db.get_settings(projects.conn(slug)).get("ap_site", {}).items()}


class Measurement(BaseModel):
    site: int = Field(ge=1)
    phase: Literal["baseline", "poc"] = "poc"
    kind: str
    label: Optional[str] = None
    rssi: Optional[float] = None
    noise: Optional[float] = None
    snr: Optional[float] = None
    tput_mbps: Optional[float] = None
    distance_m: Optional[float] = None
    value: Optional[float] = None
    ok: Optional[bool] = None
    source: str = "manual"
    note: Optional[str] = None
    extra: dict = Field(default_factory=dict)
    ts: Optional[str] = None

    @field_validator("kind")
    @classmethod
    def _kind(cls, v):
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,30}", v):
            raise ValueError("kind ต้องเป็น a-z 0-9 _")
        return v


class WalkReq(BaseModel):
    site: int = Field(ge=1)
    target: str
    duration_s: int = Field(default=120, ge=10, le=900)
    interval_s: float = Field(default=0.2, ge=0.2, le=2)
    label: Optional[str] = None


class Settings(BaseModel):
    ap_site: dict[str, int] = Field(default_factory=dict)


class CloneReq(BaseModel):
    source: str
    name: str
    customer: str = ""
    slug: Optional[str] = None


class Heartbeat(BaseModel):
    hostname: Optional[str] = None
    os: Optional[str] = None
    version: Optional[str] = None
    running: Optional[int] = None
    wifi: dict = Field(default_factory=dict)


TESTS = Literal["grid", "iperf", "wall"]


class JobReq(BaseModel):
    agent_id: str
    test: TESTS
    site: int = Field(ge=1)
    phase: Literal["baseline", "poc"] = "poc"
    label: Optional[str] = None
    distance_m: Optional[float] = None
    side: Optional[Literal["near", "far"]] = None
    kind: Optional[str] = None
    repeat: int = Field(default=3, ge=1, le=10)
    samples: int = Field(default=3, ge=1, le=10)


class JobResult(BaseModel):
    ok: bool
    message: str = ""
    measurement_ids: list[int] = Field(default_factory=list)


@app.get("/api/health")
def health():
    return {"ok": True, "projects": len(projects.list_projects())}


@app.get("/api/projects")
def list_projects():
    out = []
    for p in projects.list_projects():
        if not p["errors"]:
            cfg, cn = projects.load(p["slug"]), projects.conn(p["slug"])
            ms = db.list_measurements(cn)
            res = evaluate(cfg, ms, db.list_snapshots(cn), db.list_events(cn), ap_site(p["slug"]))
            p.update(summary=res["summary"], total=len(res["ap"]) + len(res["ise"]), measurements=len(ms),
                     last_activity=ms[-1]["ts"] if ms else None, window=cfg["measure_window"],
                     sites=len(cfg["sites"]), criteria=len(cfg["criteria"]),
                     monitor_on=bool(projects.monitor(p["slug"])))
        out.append(p)
    return out


@app.post("/api/projects")
def clone_project(r: CloneReq):
    try:
        slug = projects.clone(r.source, r.slug, r.name, r.customer)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"slug": slug}


@app.put("/api/p/{slug}/config")
def save_config(slug: str, cfg: dict):
    cfg = {k: v for k, v in cfg.items() if k != "_errors"}
    errs = projects.save(slug, cfg)
    if errs:
        raise HTTPException(422, " · ".join(errs))
    projects.start_monitor(slug)     # monitor settings may have changed
    return {"ok": True, "monitor": bool(projects.monitor(slug))}


# ---------- measuring notebooks (agents) + jobs ------------------------------------

@app.post("/api/agents/{aid}/heartbeat")
def agent_heartbeat(aid: str, hb: Heartbeat):
    return {"job": agents.heartbeat(aid, hb.model_dump())}


@app.get("/api/agents")
def list_agents():
    return agents.list_agents()


@app.post("/api/jobs/{jid}/result")
def job_result(jid: int, r: JobResult):
    if jid not in agents.JOBS:
        raise HTTPException(404)
    return agents.finish_job(jid, r.ok, r.message, r.measurement_ids)


@app.post("/api/p/{slug}/jobs")
def create_job(slug: str, j: JobReq):
    cfg = cfg_ok(slug)
    _site_ok(cfg, j.site)
    params = j.model_dump(exclude={"agent_id", "test"})
    if j.test == "iperf":
        kinds = [c["kind"] for c in cfg["criteria"] if c["type"] == "tput_min"]
        if j.kind not in kinds:
            raise HTTPException(422, f"เลือกประเภท throughput: {', '.join(kinds) or 'project นี้ไม่มีเกณฑ์ throughput'}")
        params["iperf_server"] = (cfg.get("iperf_server") or "").strip() or None   # None → agent uses the app host
    if j.test == "wall" and not (j.label and j.side):
        raise HTTPException(422, "ผนังต้องมีชื่อคู่ (label) และฝั่ง near / far")
    try:
        return agents.create_job(slug, j.agent_id, j.test, params)
    except KeyError:
        raise HTTPException(404, "ไม่พบ notebook นี้ — เปิด agent บน notebook ก่อน")


@app.get("/api/p/{slug}/jobs")
def list_jobs(slug: str):
    projects.load(slug)
    return agents.jobs_for(slug)


@app.get("/api/p/{slug}/config")
def get_config(slug: str):
    return {**projects.load(slug), "_errors": validate(projects.load(slug))}


def _site_ok(cfg, site):
    if site not in {s["id"] for s in cfg["sites"]}:
        raise HTTPException(422, f"ไม่มีจุด {site} ใน project นี้")


@app.get("/api/p/{slug}/results")
def results(slug: str):
    c, cn = cfg_ok(slug), projects.conn(slug)
    return evaluate(c, db.list_measurements(cn), db.list_snapshots(cn), db.list_events(cn), ap_site(slug))


@app.get("/api/p/{slug}/measurements")
def measurements(slug: str):
    return db.list_measurements(projects.conn(slug))


@app.post("/api/p/{slug}/measurements")
def add_measurement(slug: str, m: Measurement):
    _site_ok(projects.load(slug), m.site)
    return {"id": db.add_measurement(projects.conn(slug), m.model_dump())}


@app.delete("/api/p/{slug}/measurements/{mid}")
def delete_measurement(slug: str, mid: int):
    if not db.delete_measurement(projects.conn(slug), mid):
        raise HTTPException(404)
    return {"ok": True}


@app.get("/api/p/{slug}/events")
def events(slug: str):
    return db.list_events(projects.conn(slug))


@app.get("/api/p/{slug}/monitor")
def monitor_status(slug: str):
    mon, p = projects.load(slug).get("monitor") or {}, projects.monitor(slug)
    cn = projects.conn(slug)
    return {"type": mon.get("type", "none"), "enabled": bool(p), "target": p.source.label if p else None,
            "last_ok": p.last_ok if p else None, "last_error": p.last_error if p else None,
            "latest": list(db.last_snapshot_per_ap(cn).values())}


@app.post("/api/p/{slug}/monitor/poll")
def poll_now(slug: str):
    p = projects.monitor(slug)
    if not p:
        raise HTTPException(400, "monitor ยังไม่เปิด — ตั้ง monitor ใน project.json แล้วกด 'โหลด monitor ใหม่'")
    return p.poll_once()


@app.post("/api/p/{slug}/monitor/reload")
def reload_monitor(slug: str):
    cfg_ok(slug)
    p = projects.start_monitor(slug)
    return {"enabled": bool(p)}


@app.get("/api/p/{slug}/settings")
def get_settings(slug: str):
    return {"ap_site": ap_site(slug)}


@app.put("/api/p/{slug}/settings")
def put_settings(slug: str, s: Settings):
    site_ids = {st["id"] for st in projects.load(slug)["sites"]}
    bad = sorted({v for v in s.ap_site.values() if v not in site_ids})
    if bad:
        raise HTTPException(422, f"ไม่มีจุด {', '.join(map(str, bad))} ใน project นี้")
    db.put_settings(projects.conn(slug), {"ap_site": s.ap_site})
    return {"ok": True}


@app.post("/api/p/{slug}/walk")
def walk(slug: str, w: WalkReq):
    cfg = cfg_ok(slug)
    _site_ok(cfg, w.site)
    crit = next((c for c in cfg["criteria"] if c["type"] == "walk"), None)
    if not crit:
        raise HTTPException(400, "project นี้ไม่มีเกณฑ์ type walk")
    try:
        r = run_walk(w.target, w.duration_s, w.interval_s, crit["drop_gap_ms"])
    except Exception as e:
        raise HTTPException(502, f"ping {w.target}: {e}")
    mid = db.add_measurement(projects.conn(slug), {
        "site": w.site, "phase": "poc", "kind": "walk", "label": w.label or w.target,
        "value": r["max_gap_ms"], "source": "walk", "extra": {**r, "target": w.target, "duration_s": w.duration_s}})
    return {"id": mid, **r}


@app.get("/api/p/{slug}/export.xlsx")
def export_xlsx(slug: str):
    c, cn = cfg_ok(slug), projects.conn(slug)
    ms, snaps, evs = db.list_measurements(cn), db.list_snapshots(cn), db.list_events(cn)
    data = build_xlsx(c, evaluate(c, ms, snaps, evs, ap_site(slug)), ms, evs, snaps)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="POC_{slug}_{db.now()[:10]}.xlsx"'})


@app.get("/agent/poc_agent.py")
def agent_download():
    return FileResponse(ROOT.parent / "agent" / "poc_agent.py", filename="poc_agent.py")


@app.get("/agent/ap-checker-agent.zip")
def agent_zip():
    """agent + double-click launchers; the .command keeps its exec bit for macOS."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, mode in (("poc_agent.py", 0o644), ("start_agent.command", 0o755), ("start_agent.bat", 0o644)):
            info = zipfile.ZipInfo(f"ap-checker-agent/{name}", date_time=time.localtime()[:6])   # default is 1980
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, (ROOT.parent / "agent" / name).read_bytes())
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="ap-checker-agent.zip"'})


app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="static")
