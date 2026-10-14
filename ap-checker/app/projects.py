"""Projects: projects/<slug>/project.json (criteria, sites, monitor) + data/<slug>.sqlite (results).

One folder per project keeps customers apart and lets a finished project be archived by
moving two files.
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

from . import db
from .evaluate import validate
from .poller import Poller, make_source

ROOT = Path(__file__).resolve().parent.parent
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
_lock = threading.Lock()
_conns: dict[str, object] = {}
_monitors: dict[str, Poller] = {}


def projects_dir() -> Path:
    return Path(os.environ.get("POC_PROJECTS", ROOT / "projects"))


def data_dir() -> Path:
    return Path(os.environ.get("POC_DATA", "/data"))


class NotFound(Exception):
    pass


def _path(slug: str) -> Path:
    if not SLUG.match(slug or ""):
        raise NotFound(slug)
    p = projects_dir() / slug / "project.json"
    if not p.is_file():
        raise NotFound(slug)
    return p


def load(slug: str) -> dict:
    return json.loads(_path(slug).read_text(encoding="utf-8"))


def list_projects() -> list[dict]:
    out = []
    for p in sorted(projects_dir().glob("*/project.json")):
        slug = p.parent.name
        if not SLUG.match(slug):
            continue
        try:
            cfg = json.loads(p.read_text(encoding="utf-8"))
            errs = validate(cfg)
        except json.JSONDecodeError as e:
            cfg, errs = {}, [f"project.json อ่านไม่ได้: {e}"]
        out.append({"slug": slug, "name": cfg.get("name", slug), "customer": cfg.get("customer", ""),
                    "monitor": (cfg.get("monitor") or {}).get("type", "none"), "errors": errs})
    return out


def conn(slug: str):
    _path(slug)
    with _lock:
        if slug not in _conns:
            _conns[slug] = db.connect(str(data_dir() / f"{slug}.sqlite"))
        return _conns[slug]


def make_slug(name: str) -> str:
    """ASCII words of the name, else a timestamp (Thai-only names); made unique."""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32].strip("-")
    if len(base) < 2:
        base = "project-" + datetime.now().strftime("%Y%m%d")
    slug, n = base, 2
    while (projects_dir() / slug).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


def clone(src: str, slug: str | None, name: str, customer: str = "") -> str:
    slug = slug or make_slug(name)
    if not SLUG.match(slug):
        raise ValueError("slug ต้องเป็น a-z 0-9 และ - (2–41 ตัว) เช่น cgh-wifi-2027")
    if not name.strip():
        raise ValueError("ต้องมีชื่อโปรเจกต์")
    dst = projects_dir() / slug / "project.json"
    if dst.exists():
        raise ValueError(f"มี project '{slug}' แล้ว")
    cfg = load(src)
    cfg.update({"name": name, "customer": customer, "_source": f"cloned from {src}"})
    # never inherit someone else's controller — a clone would poll the old customer's WLC
    cfg["monitor"] = {"type": "none", "_note": "ตั้ง type c9800 (host/username/password_env) หรือ ping (targets)"}
    dst.parent.mkdir(parents=True)
    dst.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return slug


def save(slug: str, cfg: dict) -> list[str]:
    """Write project.json from the settings page; keeps the previous file as project.json.bak."""
    path = _path(slug)
    errs = validate(cfg)
    if errs:
        return errs
    path.with_suffix(".json.bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return []


# ---------- monitors ---------------------------------------------------------------

def start_monitor(slug: str) -> Poller | None:
    stop_monitor(slug)
    cfg = load(slug)
    src = make_source(cfg.get("monitor"))
    if not src:
        return None
    p = Poller(conn(slug), src, int((cfg.get("monitor") or {}).get("interval_s", 60)))
    p.start()
    _monitors[slug] = p
    return p


def stop_monitor(slug: str):
    p = _monitors.pop(slug, None)
    if p:
        p.stop()


def monitor(slug: str) -> Poller | None:
    return _monitors.get(slug)


def start_all():
    for p in list_projects():
        if not p["errors"]:
            start_monitor(p["slug"])
