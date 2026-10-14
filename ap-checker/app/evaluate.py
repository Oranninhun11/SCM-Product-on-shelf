"""Score measurements against a project's criteria. Pure functions — no DB, no I/O.

Each criterion in project.json has a `type`; its number (`no`) is only a display label,
so any project can pick, order and number its own criteria.

Statuses:
  PASS / FAIL      pass-fail criteria
  RECORD           record-only types (radius, wall_loss) once data exists
  RUNNING          stability with no fault yet but the measure window is still open
  PENDING          not enough data to decide
"""
from __future__ import annotations

from datetime import date, datetime
from statistics import median

PASS, FAIL, RECORD, RUNNING, PENDING = "PASS", "FAIL", "RECORD", "RUNNING", "PENDING"
FAULT_EVENTS = {"reboot", "disjoin", "down"}


def _snr(m: dict):
    if m.get("snr") is not None:
        return m["snr"]
    if m.get("rssi") is not None and m.get("noise") is not None:
        return m["rssi"] - m["noise"]
    return None


def _pick(ms, site, phase, *kinds):
    return [m for m in ms if m["site"] == site and m["phase"] == phase and m["kind"] in kinds]


def _agg(values, how):
    return min(values) if how == "min" else median(values)


def _r(c, site, status, value="", detail=""):
    return {"no": c["no"], "site": site, "status": status, "value": value, "detail": detail}


class Ctx:
    """Everything a scorer may need besides the criterion and site."""
    def __init__(self, cfg, ms, snaps, events, ap_site, today):
        self.ms, self.snaps, self.events, self.ap_site, self.today = ms, snaps, events, ap_site, today
        self.window_end = date.fromisoformat(cfg["measure_window"]["end"])
        self.how = cfg.get("aggregate_throughput", "median")
        self.by_no = {c["no"]: c for c in cfg["criteria"]}


# ---------- scorers, one per criterion type ----------------------------------------

def rssi_min(c, site, x: Ctx):
    vals = [m["rssi"] for m in _pick(x.ms, site, "poc", "grid") if m.get("rssi") is not None]
    if not vals:
        return _r(c, site, PENDING, detail="ยังไม่มีจุดวัด grid")
    bad = sum(v < c["min_dbm"] for v in vals)
    return _r(c, site, FAIL if bad else PASS, f"ต่ำสุด {min(vals):.0f} dBm · {len(vals)} จุด",
              f"ต่ำกว่าเกณฑ์ {bad} จุด" if bad else f"มัธยฐาน {median(vals):.0f} dBm")


def snr_min(c, site, x: Ctx):
    vals = [s for s in (_snr(m) for m in _pick(x.ms, site, "poc", "grid")) if s is not None]
    if not vals:
        return _r(c, site, PENDING, detail="ไม่มี SNR / noise ในจุดวัด grid")
    bad = sum(v < c["min_db"] for v in vals)
    return _r(c, site, FAIL if bad else PASS, f"ต่ำสุด {min(vals):.0f} dB · {len(vals)} จุด",
              f"ต่ำกว่าเกณฑ์ {bad} จุด" if bad else f"มัธยฐาน {median(vals):.0f} dB")


def radius(c, site, x: Ctx):
    pts = [m for m in _pick(x.ms, site, "poc", "grid", "radius")
           if m.get("rssi") is not None and m.get("distance_m") is not None]
    if not pts:
        return _r(c, site, PENDING, detail="ต้องมีจุดวัดที่ใส่ระยะ (m)")
    ok = [m["distance_m"] for m in pts if m["rssi"] >= c["min_dbm"]]
    if not ok:
        return _r(c, site, RECORD, "< ระยะใกล้สุดที่วัด", f"ไม่มีจุดไหนได้ ≥ {c['min_dbm']} dBm")
    return _r(c, site, RECORD, f"{max(ok):.1f} m", f"จาก {len(pts)} จุดที่มีระยะ")


def wall_loss(c, site, x: Ctx):
    sides: dict[str, dict] = {}
    for m in _pick(x.ms, site, "poc", "wall"):
        side = (m.get("extra") or {}).get("side")
        if m.get("rssi") is not None and side in ("near", "far"):
            sides.setdefault(m.get("label") or "-", {}).setdefault(side, []).append(m["rssi"])
    loss = [median(s["near"]) - median(s["far"]) for s in sides.values() if "near" in s and "far" in s]
    if not loss:
        return _r(c, site, PENDING, detail="ต้องมีคู่วัด near / far ชื่อ label เดียวกัน")
    return _r(c, site, RECORD, f"{median(loss):.1f} dB", f"{len(loss)} คู่ · ช่วง {min(loss):.1f}–{max(loss):.1f} dB")


def tput_min(c, site, x: Ctx):
    vals = [m["tput_mbps"] for m in _pick(x.ms, site, "poc", c["kind"]) if m.get("tput_mbps") is not None]
    if not vals:
        return _r(c, site, PENDING, detail=f"ยังไม่มีผล iperf3 ({c['kind']})")
    v = _agg(vals, x.how)
    label = "ต่ำสุด" if x.how == "min" else "มัธยฐาน"
    return _r(c, site, PASS if v >= c["min_mbps"] else FAIL,
              f"{label} {v:.0f} Mbps · {len(vals)} รอบ", f"ช่วง {min(vals):.0f}–{max(vals):.0f} Mbps")


def clients_retry(c, site, x: Ctx):
    poll = [s["clients"] for s in x.snaps if x.ap_site.get(s["ap_name"]) == site and s.get("clients") is not None]
    manual = [m["value"] for m in _pick(x.ms, site, "poc", "clients") if m.get("value") is not None]
    retry = [m["value"] for m in _pick(x.ms, site, "poc", "retry") if m.get("value") is not None]
    peak = max(poll + manual) if poll + manual else None
    parts = ([f"สูงสุด {peak:.0f} เครื่อง"] if peak is not None else []) + \
            ([f"retry สูงสุด {max(retry):.1f}%"] if retry else [])
    value = " · ".join(parts)
    if peak is None or not retry:
        return _r(c, site, PENDING, value, "ต้องมีทั้งจำนวน client และ retry %")
    ok = peak >= c["clients_min"] and max(retry) <= c["retry_max_pct"]
    return _r(c, site, PASS if ok else FAIL, value)


def walk(c, site, x: Ctx):
    walks = _pick(x.ms, site, "poc", "walk")
    if not walks:
        return _r(c, site, PENDING, detail="ยังไม่มีรอบเดินทดสอบ")
    drops = sum(int((w.get("extra") or {}).get("drops", 0)) for w in walks)
    worst = max((w.get("value") or 0) for w in walks)
    return _r(c, site, FAIL if drops else PASS, f"{len(walks)} รอบ · หลุด {drops} ครั้ง",
              f"ช่วงขาดนานสุด {worst:.0f} ms (เกณฑ์หลุด ≥ {c['drop_gap_ms']} ms)")


def device_compat(c, site, x: Ctx):
    devs = _pick(x.ms, site, "poc", "device")
    if not devs:
        return _r(c, site, PENDING, detail="ยังไม่ได้บันทึกอุปกรณ์")
    bad = [d.get("label") or "?" for d in devs if not d.get("ok")]
    return _r(c, site, FAIL if bad else PASS, f"{len(devs) - len(bad)}/{len(devs)} รุ่นเชื่อมได้",
              ("เชื่อมไม่ได้: " + ", ".join(bad)) if bad else "")


def stability(c, site, x: Ctx):
    site_snaps = [s for s in x.snaps if x.ap_site.get(s["ap_name"]) == site]
    faults = [e for e in x.events if e["type"] in FAULT_EVENTS and x.ap_site.get(e["ap_name"]) == site]
    faults += _pick(x.ms, site, "poc", "event")
    if faults:
        return _r(c, site, FAIL, f"{len(faults)} เหตุการณ์", "; ".join(
            f"{e.get('ts', '')[:16]} {e.get('type') or e.get('label') or 'manual'}" for e in faults[:5]))
    if not site_snaps:
        return _r(c, site, PENDING, detail="monitor ยังไม่เห็น AP ของจุดนี้")
    ts = sorted(s["ts"] for s in site_snaps)
    hours = (datetime.fromisoformat(ts[-1]) - datetime.fromisoformat(ts[0])).total_seconds() / 3600
    value = f"สังเกต {hours:.0f} ชม. · {len(site_snaps)} รอบ poll"
    if datetime.fromisoformat(ts[-1]).date() < x.window_end:
        if x.today <= x.window_end:
            return _r(c, site, RUNNING, value, f"ยังไม่มี reboot / หลุด · ตัดสินเมื่อจบช่วงวัด {x.window_end}")
        return _r(c, site, PENDING, value, f"monitor หยุดก่อนจบช่วงวัด {x.window_end} — ตัดสินไม่ได้")
    return _r(c, site, PASS, value, "ไม่มี reboot / หลุด")


def _compare_metric(ref, site, phase, x: Ctx):
    """One phase's headline value for a comparable criterion → (value, unit, tolerance key)."""
    t = ref["type"]
    if t == "rssi_min":
        vals = [m["rssi"] for m in _pick(x.ms, site, phase, "grid") if m.get("rssi") is not None]
        return (median(vals) if vals else None), "dBm", "rssi_db"
    if t == "snr_min":
        vals = [s for s in (_snr(m) for m in _pick(x.ms, site, phase, "grid")) if s is not None]
        return (median(vals) if vals else None), "dB", "snr_db"
    vals = [m["tput_mbps"] for m in _pick(x.ms, site, phase, ref["kind"]) if m.get("tput_mbps") is not None]
    return (_agg(vals, x.how) if vals else None), "Mbps", "tput_pct"


def compare(c, site, x: Ctx):
    tol = c.get("tolerance", {})
    missing, worse, lines = [], [], []
    for no in c["refs"]:
        ref = x.by_no[no]
        name = f"#{no} {ref['title'].split(' ')[0]}"
        b, unit, tkey = _compare_metric(ref, site, "baseline", x)
        p, _, _ = _compare_metric(ref, site, "poc", x)
        if b is None or p is None:
            missing.append(name)
            continue
        lines.append(f"{name} {b:.0f}→{p:.0f} {unit}")
        floor = b * (1 - tol.get(tkey, 0) / 100) if tkey == "tput_pct" else b - tol.get(tkey, 0)
        if p < floor:
            worse.append(name)
    value = " · ".join(lines)
    if worse:
        return _r(c, site, FAIL, value, "แย่กว่าเดิม: " + ", ".join(worse))
    if missing:
        return _r(c, site, PENDING, value, "ยังขาดคู่ก่อน/หลัง: " + ", ".join(missing))
    return _r(c, site, PASS, value)


SCORERS = {"rssi_min": rssi_min, "snr_min": snr_min, "radius": radius, "wall_loss": wall_loss,
           "tput_min": tput_min, "clients_retry": clients_retry, "walk": walk,
           "device_compat": device_compat, "stability": stability, "compare": compare}

REQUIRED = {"rssi_min": ["min_dbm"], "snr_min": ["min_db"], "radius": ["min_dbm"], "tput_min": ["kind", "min_mbps"],
            "clients_retry": ["clients_min", "retry_max_pct"], "walk": ["drop_gap_ms"], "compare": ["refs"]}


def ise_usecase(u, ms):
    rows = sorted((m for m in ms if m["kind"] == "ise" and int(m.get("value") or 0) == u["no"]),
                  key=lambda m: m.get("ts", ""))
    latest = {}
    for m in rows:
        latest[(m.get("extra") or {}).get("case")] = m
    pos, neg = latest.get("positive"), latest.get("negative")
    if (pos and not pos.get("ok")) or (neg and not neg.get("ok")):
        status = FAIL
    elif pos and neg:
        status = PASS
    else:
        status = PENDING

    def mark(r):
        return "—" if r is None else ("ผ่าน" if r.get("ok") else "ไม่ผ่าน")
    return {"no": u["no"], "status": status, "value": f"บวก {mark(pos)} · ลบ {mark(neg)}",
            "detail": " / ".join(r.get("note") or "" for r in (pos, neg) if r and r.get("note"))}


def validate(cfg: dict) -> list[str]:
    """Mistakes a project author can make in project.json — shown in the UI instead of a crash."""
    errs = []
    for key in ("name", "measure_window", "sites", "criteria"):
        if key not in cfg:
            errs.append(f"ขาด '{key}'")
    if errs:
        return errs
    # shapes the settings page can produce by clearing a field — each would crash scoring for every page
    mw = cfg["measure_window"] if isinstance(cfg["measure_window"], dict) else {}
    try:
        date.fromisoformat(mw.get("end") or "")       # stability is judged against it
    except (TypeError, ValueError):
        errs.append("ช่วงวัดผล: วันจบไม่ถูกต้อง")
    if not isinstance(cfg["sites"], list) or not all(isinstance(s, dict) for s in cfg["sites"]):
        errs.append("sites ต้องเป็นรายการจุดทดสอบ")
    if not isinstance(cfg["criteria"], list) or not all(isinstance(c, dict) for c in cfg["criteria"]):
        errs.append("criteria ต้องเป็นรายการเกณฑ์")
    if errs:
        return errs
    ids = [s.get("id") for s in cfg["sites"]]
    if len(ids) != len(set(ids)):
        errs.append("sites: id จุดทดสอบซ้ำกัน")
    site_ids = set(ids)
    by_no = {}
    for c in cfg["criteria"]:
        no, t = c.get("no"), c.get("type")
        if no in by_no:
            errs.append(f"#{no}: เลขข้อซ้ำ")
        by_no[no] = c
        if t not in SCORERS:
            errs.append(f"#{no}: type '{t}' ไม่รู้จัก — ใช้ได้: {', '.join(SCORERS)}")
            continue
        for k in REQUIRED.get(t, []):
            v = c.get(k)
            if k == "kind":
                ok = isinstance(v, str) and v.strip()
            elif k == "refs":
                ok = isinstance(v, list) and v           # empty refs would score PASS with nothing measured
            else:
                ok = isinstance(v, (int, float)) and not isinstance(v, bool)
            if not ok:
                errs.append(f"#{no}: {t} ต้องมี '{k}'" + ("" if k in ("kind", "refs") else " เป็นตัวเลข"))
        if set(c.get("sites", [])) - site_ids:
            errs.append(f"#{no}: sites {sorted(set(c['sites']) - site_ids)} ไม่มีในรายการ sites")
    mon = cfg.get("monitor") or {}
    if mon.get("type") == "ping":
        targets = mon.get("targets") or {}
        if not targets:
            errs.append("monitor ping: ต้องมี AP อย่างน้อย 1 ตัว")
        errs += [f"monitor ping: {name} ยังไม่มี IP" for name, ip in targets.items() if not str(ip).strip()]
    for c in cfg["criteria"]:
        for ref in c.get("refs", []) if c.get("type") == "compare" else []:
            if by_no.get(ref, {}).get("type") not in ("rssi_min", "snr_min", "tput_min"):
                errs.append(f"#{c['no']}: refs #{ref} ต้องเป็นข้อที่ type rssi_min / snr_min / tput_min")
    return errs


def evaluate(cfg: dict, ms: list[dict], snaps: list[dict], events: list[dict],
             ap_site: dict[str, int], today: date | None = None) -> dict:
    x = Ctx(cfg, ms, snaps, events, ap_site, today or date.today())
    out = [SCORERS[c["type"]](c, site, x) for c in cfg["criteria"] for site in c["sites"]]
    ise = [ise_usecase(u, ms) for u in cfg.get("ise_usecases", [])]
    summary: dict[str, int] = {}
    for r in out + ise:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    return {"ap": out, "ise": ise, "summary": summary}
