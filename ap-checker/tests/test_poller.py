from pathlib import Path

from app import db
from app.poller import C9800Source, PingSource, Poller, make_source

FX = Path(__file__).parent / "fixtures"
UPTIME = (FX / "c9800_ap_uptime.txt").read_text()
CLIENTS = (FX / "c9800_client_summary.txt").read_text()


def fake(outputs):
    it = iter(outputs)

    def run(cmds):
        o = next(it)
        if isinstance(o, Exception):
            raise o
        return dict(zip(cmds, o))
    return run


def c9800(outputs):
    return C9800Source({"type": "c9800", "host": "10.0.0.5"}, run_cmds=fake(outputs))


def events(conn):
    return [(e["ap_name"], e["type"]) for e in db.list_events(conn)]


def test_poll_snapshots_then_detects_reboot_and_survives_ssh_error():
    conn = db.connect(":memory:")
    rebooted = UPTIME.replace("45 minutes 10 seconds                          44 minutes 2 seconds",
                              "2 minutes 0 seconds                            1 minute 30 seconds")
    p = Poller(conn, c9800([(UPTIME, CLIENTS), TimeoutError("ssh timeout"), (rebooted, CLIENTS)]))

    assert p.poll_once() == {"ok": True, "aps": 3, "clients": {"SA-POC-OFFICE": 3, "SA-POC-F1": 1, "SA-POC-CR": 0}}
    assert events(conn) == []
    assert {s["ap_name"]: s["clients"] for s in db.list_snapshots(conn)}["SA-POC-CR"] == 0
    assert p.poll_once()["ok"] is False                     # controller unreachable → logged, no AP fault
    assert p.poll_once()["ok"] is True
    assert events(conn) == [(None, "poll_error"), ("SA-POC-OFFICE", "reboot")]


def test_restart_resumes_from_last_snapshot():
    conn = db.connect(":memory:")
    Poller(conn, c9800([(UPTIME, CLIENTS)])).poll_once()
    vanished = "\n".join(l for l in UPTIME.splitlines() if not l.startswith("SA-POC-CR"))
    Poller(conn, c9800([(vanished, CLIENTS)])).poll_once()   # container restarted between polls
    assert events(conn) == [("SA-POC-CR", "disjoin")]


def test_ping_monitor_down_then_up():
    conn = db.connect(":memory:")
    state = {"10.0.0.21": True, "10.0.0.22": True}
    src = PingSource({"type": "ping", "targets": {"AP-A": "10.0.0.21", "AP-B": "10.0.0.22"}},
                     ping=lambda ip: state[ip])
    p = Poller(conn, src)
    p.poll_once()
    state["10.0.0.22"] = False
    p.poll_once()                       # one missed round is not yet a down
    p.poll_once()
    p.poll_once()                       # still down → no duplicate event
    state["10.0.0.22"] = True
    p.poll_once()
    assert events(conn) == [("AP-B", "down"), ("AP-B", "up")]
    assert all(s["clients"] is None for s in db.list_snapshots(conn))   # ping can't count clients


def test_make_source_needs_a_target():
    assert make_source(None) is None
    assert make_source({"type": "c9800", "host": ""}) is None          # Siam Aisin before pre-stage
    assert make_source({"type": "ping", "targets": {}}) is None
    assert isinstance(make_source({"type": "ping", "targets": {"A": "1.2.3.4"}}), PingSource)


# --- QA 14 Oct 2026: home-lab logged 27 "down" and 0 "up" for one AP over 6 days ---

def ping_poller(conn, state):
    src = PingSource({"type": "ping", "targets": {"HOME-AP": "10.0.0.9"}}, ping=lambda ip: state["up"])
    return Poller(conn, src)


def test_single_ap_back_after_down_logs_up():
    conn, state = db.connect(":memory:"), {"up": True}
    p = ping_poller(conn, state)
    p.poll_once()
    state["up"] = False
    p.poll_once(); p.poll_once()
    state["up"] = True
    p.poll_once()
    assert events(conn) == [("HOME-AP", "down"), ("HOME-AP", "up")]


def test_restart_while_ap_down_does_not_log_down_again(monkeypatch):
    clock = iter(f"2026-10-09T10:{m:02d}:00+07:00" for m in range(60))   # real polls are ≥30 s apart
    monkeypatch.setattr(db, "now", lambda: next(clock))
    conn, state = db.connect(":memory:"), {"up": True}
    p = ping_poller(conn, state)
    p.poll_once()
    state["up"] = False
    p.poll_once(); p.poll_once()
    for _ in range(3):                  # container restart / settings saved → new Poller each time
        ping_poller(conn, state).poll_once()
    state["up"] = True
    ping_poller(conn, state).poll_once()
    assert events(conn) == [("HOME-AP", "down"), ("HOME-AP", "up")]


def test_one_missed_ping_poll_is_not_a_down():
    """Monitor host waking from sleep misses one round; an AP reboot misses several."""
    conn, state = db.connect(":memory:"), {"up": True}
    p = ping_poller(conn, state)
    p.poll_once()
    state["up"] = False
    p.poll_once()
    state["up"] = True
    p.poll_once()
    assert events(conn) == []
