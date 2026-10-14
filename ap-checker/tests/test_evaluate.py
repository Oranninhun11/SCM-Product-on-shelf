import json
from datetime import date
from pathlib import Path

import pytest

from app.evaluate import evaluate

CFG = json.loads((Path(__file__).parents[1] / "projects" / "siam-aisin-fac5" / "project.json").read_text(encoding="utf-8"))
AP_SITE = {"SA-POC-OFFICE": 1, "SA-POC-CR": 2, "SA-POC-F1": 3}


def m(site, kind, phase="poc", **kw):
    return {"site": site, "phase": phase, "kind": kind, "ts": kw.pop("ts", "2026-11-05T10:00:00+07:00"),
            "extra": kw.pop("extra", {}), **kw}


def run(ms, snaps=(), events=(), today=date(2026, 11, 10)):
    return evaluate(CFG, list(ms), list(snaps), list(events), AP_SITE, today)


def get(res, no, site):
    return next(r for r in res["ap"] if r["no"] == no and r["site"] == site)


def test_matrix_shape_matches_committed_criteria():
    res = run([])
    # 11 criteria; #3 F1 only, #4 CR only, #7 Office only, #8 F1 only → 7×3 + 4 = 25 cells
    assert len(res["ap"]) == 25
    assert {(r["no"], r["site"]) for r in res["ap"] if r["no"] in (3, 4, 7, 8)} == {(3, 3), (4, 2), (7, 1), (8, 3)}
    assert all(r["status"] == "PENDING" for r in res["ap"] + res["ise"])
    assert len(res["ise"]) == 5


def test_c1_rssi_every_point_must_pass():
    ok = [m(1, "grid", rssi=v) for v in (-50, -60, -65)]
    assert get(run(ok), 1, 1)["status"] == "PASS"
    assert get(run(ok + [m(1, "grid", rssi=-66)]), 1, 1)["status"] == "FAIL"
    assert get(run([m(1, "grid", phase="baseline", rssi=-80)]), 1, 1)["status"] == "PENDING"  # baseline ≠ POC


def test_c2_snr_from_noise():
    assert get(run([m(2, "grid", rssi=-60, noise=-90)]), 2, 2)["status"] == "PASS"   # 30 dB
    assert get(run([m(2, "grid", rssi=-70, noise=-90)]), 2, 2)["status"] == "FAIL"   # 20 dB
    assert get(run([m(2, "grid", rssi=-60)]), 2, 2)["status"] == "PENDING"           # Windows: no noise
    assert get(run([m(2, "grid", rssi=-60, snr=26)]), 2, 2)["status"] == "PASS"      # manual SNR from survey tool


def test_c3_radius_is_farthest_point_still_at_threshold():
    ms = [m(3, "grid", rssi=-55, distance_m=10), m(3, "grid", rssi=-64, distance_m=22),
          m(3, "radius", rssi=-70, distance_m=30)]
    r = get(run(ms), 3, 3)
    assert r["status"] == "RECORD" and r["value"] == "22.0 m"


def test_c4_wall_attenuation_pairs():
    ms = [m(2, "wall", label="W1", rssi=-50, extra={"side": "near"}),
          m(2, "wall", label="W1", rssi=-62, extra={"side": "far"}),
          m(2, "wall", label="W2", rssi=-48, extra={"side": "near"}),
          m(2, "wall", label="W2", rssi=-56, extra={"side": "far"}),
          m(2, "wall", label="W3", rssi=-40, extra={"side": "near"})]  # unpaired → ignored
    r = get(run(ms), 4, 2)
    assert r["status"] == "RECORD" and r["value"] == "10.0 dB" and "2 คู่" in r["detail"]


def test_c5_c6_throughput_uses_median():
    ms = [m(1, "tput_10m", tput_mbps=v) for v in (250, 320, 340)]
    assert get(run(ms), 5, 1)["status"] == "PASS"                       # median 320
    assert get(run([m(1, "tput_edge", tput_mbps=90)]), 6, 1)["status"] == "FAIL"
    assert get(run([m(1, "tput_edge", tput_mbps=100)]), 6, 1)["status"] == "PASS"


def test_c7_needs_both_clients_and_retry():
    snaps = [{"ts": "2026-11-05T10:00:00+07:00", "ap_name": "SA-POC-OFFICE", "clients": 27},
             {"ts": "2026-11-05T10:00:00+07:00", "ap_name": "SA-POC-F1", "clients": 40}]  # other site
    assert get(run([], snaps), 7, 1)["status"] == "PENDING"
    assert get(run([m(1, "retry", value=8.5)], snaps), 7, 1)["status"] == "PASS"
    assert get(run([m(1, "retry", value=12)], snaps), 7, 1)["status"] == "FAIL"
    lowsnap = [{**snaps[0], "clients": 20}]
    assert get(run([m(1, "retry", value=5)], lowsnap), 7, 1)["status"] == "FAIL"
    assert get(run([m(1, "retry", value=5), m(1, "clients", value=25)], lowsnap), 7, 1)["status"] == "PASS"


def test_c8_walk_any_drop_fails():
    clean = m(3, "walk", value=400, extra={"drops": 0})
    assert get(run([clean]), 8, 3)["status"] == "PASS"
    assert get(run([clean, m(3, "walk", value=1600, extra={"drops": 1})]), 8, 3)["status"] == "FAIL"


def test_c9_every_device_model_must_connect():
    ms = [m(1, "device", label="Zebra TC21", ok=True), m(1, "device", label="ThinkPad", ok=True)]
    assert get(run(ms), 9, 1)["status"] == "PASS"
    r = get(run(ms + [m(1, "device", label="Honeywell EDA51", ok=False)]), 9, 1)
    assert r["status"] == "FAIL" and "Honeywell EDA51" in r["detail"]


def snap(ap, ts):
    return {"ts": ts, "ap_name": ap, "uptime_s": 1, "join_uptime_s": 1, "clients": 0}


def test_c10_running_until_window_end_then_pass():
    snaps = [snap("SA-POC-CR", "2026-11-02T08:00:00+07:00"), snap("SA-POC-CR", "2026-11-10T08:00:00+07:00")]
    assert get(run([], snaps), 10, 2)["status"] == "RUNNING"
    full = snaps + [snap("SA-POC-CR", "2026-11-20T18:00:00+07:00")]
    assert get(run([], full, today=date(2026, 11, 21)), 10, 2)["status"] == "PASS"
    assert get(run([], snaps, today=date(2026, 11, 25)), 10, 2)["status"] == "PENDING"  # poller stopped early


def test_c10_fault_fails_only_its_site():
    snaps = [snap("SA-POC-CR", "2026-11-02T08:00:00+07:00"), snap("SA-POC-F1", "2026-11-02T08:00:00+07:00")]
    ev = [{"ts": "2026-11-04T02:00:00+07:00", "ap_name": "SA-POC-F1", "type": "reboot"},
          {"ts": "2026-11-04T02:00:00+07:00", "ap_name": None, "type": "poll_error"}]
    res = run([], snaps, ev)
    assert get(res, 10, 3)["status"] == "FAIL"
    assert get(res, 10, 2)["status"] == "RUNNING"   # poll_error is not an AP fault


def test_c11_before_after():
    base = [m(1, "grid", "baseline", rssi=-62, noise=-90), m(1, "tput_10m", "baseline", tput_mbps=180),
            m(1, "tput_edge", "baseline", tput_mbps=60)]
    poc = [m(1, "grid", rssi=-55, noise=-90), m(1, "tput_10m", tput_mbps=520), m(1, "tput_edge", tput_mbps=140)]
    assert get(run(base + poc), 11, 1)["status"] == "PASS"
    assert get(run(base + poc[:1]), 11, 1)["status"] == "PENDING"
    worse = [m(1, "grid", rssi=-65, noise=-90)] + poc[1:]
    r = get(run(base + worse), 11, 1)
    assert r["status"] == "FAIL" and "#1 RSSI" in r["detail"]


@pytest.mark.parametrize("rows,status", [
    ([("positive", True)], "PENDING"),
    ([("positive", True), ("negative", True)], "PASS"),
    ([("positive", True), ("negative", False)], "FAIL"),
    ([("positive", False), ("positive", True), ("negative", True)], "PASS"),  # latest retest wins
])
def test_ise_usecase(rows, status):
    ms = [m(1, "ise", value=2, ok=ok, ts=f"2026-11-1{i}T10:00:00+07:00", extra={"case": case})
          for i, (case, ok) in enumerate(rows)]
    assert run(ms)["ise"][1]["status"] == status
    assert run(ms)["ise"][0]["status"] == "PENDING"


# ---- multi-project: criteria are driven by type, not by number ----------------------

HOME = json.loads((Path(__file__).parents[1] / "projects" / "home-lab" / "project.json").read_text(encoding="utf-8"))


def test_any_numbering_and_site_count():
    from app.evaluate import validate
    cfg = {"name": "x", "measure_window": {"end": "2026-12-31"},
           "sites": [{"id": i, "name": f"S{i}"} for i in range(1, 6)],
           "criteria": [{"no": "A1", "type": "tput_min", "kind": "tput_near", "min_mbps": 500, "sites": [5],
                         "title": "Tput", "group": "g", "target": "≥500"},
                        {"no": "B", "type": "rssi_min", "min_dbm": -67, "sites": [1, 5], "title": "RSSI"}]}
    assert validate(cfg) == []
    res = evaluate(cfg, [m(5, "tput_near", tput_mbps=650), m(5, "grid", rssi=-66)], [], [], {}, date(2026, 11, 1))
    got = {(r["no"], r["site"]): r["status"] for r in res["ap"]}
    assert got == {("A1", 5): "PASS", ("B", 1): "PENDING", ("B", 5): "PASS"}   # −66 passes a −67 bar


def test_validate_catches_author_mistakes():
    from app.evaluate import validate
    bad = {"name": "x", "measure_window": {"end": "2026-12-31"}, "sites": [{"id": 1, "name": "a"}],
           "criteria": [{"no": 1, "type": "tput_min", "sites": [1, 2], "min_mbps": 1},
                        {"no": 1, "type": "compare", "refs": [9], "sites": [1]}]}
    errs = " | ".join(validate(bad))
    assert "ต้องมี 'kind'" in errs and "[2]" in errs and "ซ้ำ" in errs and "refs #9" in errs
    assert validate(HOME) == [] and validate(CFG) == []


def test_home_lab_ping_down_fails_stability():
    ev = [{"ts": "2026-10-09T03:00:00+07:00", "ap_name": "HOME-AP", "type": "down"}]
    snaps = [snap("HOME-AP", "2026-10-08T20:00:00+07:00")]
    res = evaluate(HOME, [], snaps, ev, {"HOME-AP": 1}, date(2026, 10, 9))
    assert next(r for r in res["ap"] if r["no"] == 9)["status"] == "FAIL"
    res = evaluate(HOME, [], snaps, [], {"HOME-AP": 1}, date(2026, 10, 9))
    assert next(r for r in res["ap"] if r["no"] == 9)["status"] == "RUNNING"


def test_validate_ping_monitor_needs_targets():
    from app.evaluate import validate
    base = {k: HOME[k] for k in ("name", "measure_window", "sites", "criteria")}
    assert any("ping" in e for e in validate({**base, "monitor": {"type": "ping", "targets": {}}}))
    assert any("AP-1" in e for e in validate({**base, "monitor": {"type": "ping", "targets": {"AP-1": ""}}}))
    assert validate({**base, "monitor": {"type": "ping", "targets": {"AP-1": "10.0.0.5"}}}) == []
    assert validate({**base, "monitor": {"type": "c9800", "host": ""}}) == []     # Siam Aisin before pre-stage
    dup = {**base, "sites": base["sites"] + [dict(base["sites"][0])]}
    assert any("ซ้ำ" in e for e in validate(dup))


# --- QA 14 Oct 2026: values the settings page can send must not crash the home page ---
from app.evaluate import validate


def cfg_with(**patch):
    c = json.loads(json.dumps(CFG))
    for path, v in patch.items():
        o = c
        *ks, last = path.split("__")
        for k in ks:
            o = o[int(k)] if k.isdigit() else o[k]
        o[int(last) if last.isdigit() else last] = v
    return c


@pytest.mark.parametrize("path,value", [
    ("measure_window__end", ""),            # date input cleared
    ("measure_window__end", "2026-13-40"),
    ("criteria__0__min_dbm", None),        # number input cleared → null
    ("criteria__0__min_dbm", "-65"),
    ("sites", "x"),
])
def test_validate_rejects_values_that_would_crash_scoring(path, value):
    assert validate(cfg_with(**{path: value}))


def test_compare_without_refs_is_rejected_not_a_free_pass():
    c = cfg_with()
    c["criteria"].append({"no": 99, "type": "compare", "group": "", "title": "ก่อน vs หลัง", "target": "",
                          "sites": [1], "refs": []})
    assert any("#99" in e for e in validate(c))
