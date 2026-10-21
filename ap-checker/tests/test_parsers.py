from pathlib import Path

import pytest

from agent.poc_agent import corewlan_link, parse_iperf3, parse_macos, parse_windows
from app.parsers import detect_events, parse_ap_uptime, parse_client_summary, parse_ping

FX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def no_lan_broadcast(monkeypatch):
    """Tests must never find a real APCheck on the office LAN; tests that want one patch it back."""
    import agent.poc_agent as pa
    monkeypatch.setattr(pa, "discover_apcheck", lambda: None)


def read(name):
    return (FX / name).read_text(encoding="utf-8")


def test_macos_current_link_only():
    w = parse_macos(read("macos_system_profiler.txt"))
    # real capture from this Mac on 7 Oct: en0 current link, not "Other Local Wi-Fi Networks" or awdl0
    assert w["rssi"] == -59 and w["noise"] == -80
    assert w["channel"] == 5 and w["band"] == "2 GHz" and w["width_mhz"] == 20
    assert w["phy"] == "802.11ax" and w["rssi_estimated"] is False


def test_macos_zero_dbm_glitch_is_rejected():
    # macOS returns "0 dBm" on ~half of reads (seen live 7 Oct) — must not become a data point
    txt = read("macos_system_profiler.txt").replace("Signal / Noise: -59 dBm", "Signal / Noise: 0 dBm", 1)
    assert parse_macos(txt).get("rssi") is None


def test_corewlan_link_matches_system_profiler_shape():
    # values read live via CoreWLAN on this Mac, 21 Oct 2026 (same link system_profiler showed)
    w = corewlan_link(rssi=-61, noise=-90, tx=720.0, phy=6, channel=149, band=2, width=3)
    assert w == {"phy": "802.11ax", "rssi_estimated": False, "rssi": -61.0, "noise": -90.0,
                 "channel": 149, "band": "5 GHz", "width_mhz": 80, "tx_rate_mbps": 720.0}


def test_corewlan_link_not_connected():
    # rssi 0 = no association; must not become a data point, same as the "0 dBm" glitch
    assert corewlan_link(rssi=0, noise=0, tx=0.0, phy=0, channel=0, band=0, width=0) == {}


def test_sample_wifi_skips_invalid_reads(monkeypatch):
    import agent.poc_agent as pa
    reads = iter([{"rssi": None}, {"rssi": -60, "noise": -90}, {"rssi": None}, {"rssi": -62, "noise": -91},
                  {"rssi": -58, "noise": -90}])
    monkeypatch.setattr(pa, "read_wifi", lambda: next(reads))
    monkeypatch.setattr(pa.time, "sleep", lambda s: None)
    w = pa.sample_wifi(3)
    assert w["rssi"] == -60 and w["noise"] == -90 and w["samples"] == 3


def test_windows_signal_percent_is_estimated():
    w = parse_windows(read("windows_netsh.txt"))
    assert w["ssid"] == "SA-POC" and w["bssid"] == "70:7d:b9:00:11:22"
    assert w["channel"] == 36 and w["phy"] == "802.11be"
    assert w["rssi"] == -58 and w["rssi_estimated"] is True  # 84 % / 2 − 100
    assert w["rx_rate_mbps"] == 2882
    assert "noise" not in w


def test_windows_prefers_real_rssi():
    txt = read("windows_netsh.txt").replace("    Profile ", "    Rssi                   : -52\n    Profile ")
    w = parse_windows(txt)
    assert w["rssi"] == -52 and w["rssi_estimated"] is False


def test_windows_disconnected():
    assert parse_windows(read("windows_netsh.txt").replace(": connected", ": disconnected")) == {}


def test_iperf3_downlink_mbps():
    assert parse_iperf3({"end": {"sum_received": {"bits_per_second": 512.5e6}}}) == 512.5
    with pytest.raises(RuntimeError, match="unable to connect"):
        parse_iperf3({"error": "unable to connect to server"})


def test_ap_uptime_two_durations():
    aps = parse_ap_uptime(read("c9800_ap_uptime.txt"))
    assert set(aps) == {"SA-POC-F1", "SA-POC-OFFICE", "SA-POC-CR"}
    assert aps["SA-POC-F1"]["uptime_s"] == 2 * 86400 + 3 * 3600 + 4 * 60 + 5
    assert aps["SA-POC-F1"]["join_uptime_s"] == 2 * 86400 + 2 * 3600 + 59 * 60 + 1
    assert aps["SA-POC-OFFICE"] == {"uptime_s": 2710, "join_uptime_s": 2642}
    # "0 hour 0 minute" units must not split the duration early
    assert aps["SA-POC-CR"] == {"uptime_s": 86430, "join_uptime_s": 86401}


def test_client_summary_counts_per_ap():
    assert parse_client_summary(read("c9800_client_summary.txt")) == {"SA-POC-OFFICE": 3, "SA-POC-F1": 1}


def test_detect_events():
    prev = {"A": {"uptime_s": 1000, "join_uptime_s": 900},
            "B": {"uptime_s": 1000, "join_uptime_s": 900},
            "C": {"uptime_s": 1000, "join_uptime_s": 900},
            "D": {"uptime_s": 1000, "join_uptime_s": 900}}
    cur = {"A": {"uptime_s": 1060, "join_uptime_s": 960},   # healthy
           "B": {"uptime_s": 30, "join_uptime_s": 10},      # rebooted
           "C": {"uptime_s": 1060, "join_uptime_s": 20},    # re-joined without reboot
           "E": {"uptime_s": 5, "join_uptime_s": 5}}        # new AP; D vanished
    ev = {(e["ap_name"], e["type"]) for e in detect_events(prev, cur)}
    assert ev == {("B", "reboot"), ("C", "disjoin"), ("D", "disjoin"), ("E", "join")}


def test_first_poll_emits_nothing():
    assert detect_events({}, {"A": {"uptime_s": 5, "join_uptime_s": 5}}) == []


def test_ping_gap_counts_as_drop():
    r = parse_ping(read("ping_gap.txt"), interval_s=0.2, drop_gap_ms=1000)
    assert r["sent"] == 12 and r["received"] == 5
    assert r["max_gap_ms"] == pytest.approx(1200)   # seq 3–8 missing
    assert r["drops"] == 1                          # seq 11 alone (200 ms) is not a drop
    assert r["rtt_max_ms"] == 12.4


def test_ping_clean():
    txt = "\n".join(f"64 bytes from x: icmp_seq={i} ttl=64 time=2.0 ms" for i in range(1, 11))
    txt += "\n10 packets transmitted, 10 received, 0% packet loss"
    r = parse_ping(txt, 0.2, 1000)
    assert r["drops"] == 0 and r["max_gap_ms"] == 0 and r["loss_pct"] == 0


def test_iperf_to_own_machine_is_detected():
    from agent.poc_agent import is_local_path
    assert is_local_path("127.0.0.1", 5201) is True
    assert is_local_path("localhost", 5201) is True
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("192.0.2.1", 9))           # TEST-NET, nothing is sent for UDP connect
    own_ip = s.getsockname()[0]
    s.close()
    assert is_local_path(own_ip, 5201) is True     # Docker on this Mac + agent on this Mac
    assert is_local_path("192.0.2.1", 5201) is False


def test_agent_refuses_loopback_iperf(monkeypatch):
    import agent.poc_agent as pa
    monkeypatch.setattr(pa, "run_iperf3", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run")))
    with pytest.raises(SystemExit, match="loopback"):
        pa.main(["--app", "http://localhost:8080", "--project", "home-lab", "iperf", "--site", "1",
                 "--kind", "tput_10m"])


def test_web_job_runs_same_measurers_and_reports_guard_errors(monkeypatch):
    import argparse
    import agent.poc_agent as pa
    base = argparse.Namespace(port=5201, time=10, parallel=4, iperf3="iperf3", allow_local=False)
    seen = {}

    def fake_grid(a, label, distance):
        seen.update(project=a.project, site=a.site, phase=a.phase, label=label, distance=distance)
        return [11], "G05: RSSI -60"
    monkeypatch.setattr(pa, "measure_grid", fake_grid)
    job = {"id": 1, "project": "home-lab", "test": "grid",
           "params": {"site": 2, "phase": "baseline", "label": "G05", "distance_m": 4.0}}
    assert pa.run_job("http://x:8080", job, base) == (True, "G05: RSSI -60", [11])
    assert seen == {"project": "home-lab", "site": 2, "phase": "baseline", "label": "G05", "distance": 4.0}

    # loopback guard raises SystemExit — must come back as a failed job, not kill the agent
    ok, msg, ids = pa.run_job("http://127.0.0.1:8080", {**job, "test": "iperf", "params": {"site": 1, "kind": "tput_10m"}}, base)
    assert ok is False and "loopback" in msg and ids == []


def test_web_iperf_job_uses_project_iperf_server(monkeypatch):
    """One notebook runs the app AND the agent: speed test must aim at the wired host set in the project."""
    import argparse
    import agent.poc_agent as pa
    base = argparse.Namespace(port=5201, time=10, parallel=4, iperf3="iperf3", allow_local=False)
    seen = {}
    monkeypatch.setattr(pa, "measure_iperf", lambda a, on_run=print: (seen.update(server=a.iperf_server), ([7], "ok"))[1])
    job = {"id": 2, "project": "home-lab", "test": "iperf",
           "params": {"site": 1, "kind": "tput_10m", "iperf_server": "192.0.2.10"}}
    assert pa.run_job("http://localhost:8080", job, base) == (True, "ok", [7])
    assert seen == {"server": "192.0.2.10"}


def test_loopback_refusal_points_to_project_setting():
    import argparse
    import agent.poc_agent as pa
    base = argparse.Namespace(port=5201, time=10, parallel=4, iperf3="iperf3", allow_local=False)
    ok, msg, _ = pa.run_job("http://localhost:8080", {"id": 3, "project": "home-lab", "test": "iperf",
                                                      "params": {"site": 1, "kind": "tput_10m"}}, base)
    assert ok is False and "iperf3 server" in msg and "ตั้งค่าโปรเจกต์" in msg


def test_only_one_agent_per_machine():
    """Two agents share ~/.poc_agent.json's id; the server can't tell them apart and kills each other's jobs."""
    from agent.poc_agent import single_instance
    first = single_instance(port=0xC0DE)
    assert first is not None
    assert single_instance(port=0xC0DE) is None
    first.close()
    again = single_instance(port=0xC0DE)
    assert again is not None
    again.close()


def test_iperf_job_that_fails_midway_reports_the_runs_it_saved(monkeypatch):
    """QA 14 Oct 2026: run 1 was saved and scored, but the job said error with no ids."""
    import argparse
    import agent.poc_agent as pa
    runs = iter([412.0, RuntimeError("unable to connect to server")])

    def iperf(*_a):
        r = next(runs)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(pa, "iperf_server", lambda a: "10.0.0.10")
    monkeypatch.setattr(pa, "sample_wifi", lambda n: {"rssi": -55.0})
    monkeypatch.setattr(pa, "run_iperf3", iperf)
    monkeypatch.setattr(pa, "post", lambda a, body: 41)
    base = argparse.Namespace(port=5201, time=10, parallel=4, iperf3="iperf3", allow_local=False)
    job = {"id": 1, "project": "home-lab", "test": "iperf",
           "params": {"site": 1, "kind": "tput_10m", "repeat": 3, "samples": 1}}
    ok, msg, ids = pa.run_job("http://x:8080", job, base)
    assert ok is False and ids == [41]
    assert "1/3" in msg and "unable to connect" in msg


# ---------------------------------------------------------------- APCheck.exe as the speed endpoint

def _fake_apcheck_server():
    """Speaks APCheck's endpoint protocol: 'DOWN <ms>\\n' → stream bytes for <ms>, then close."""
    import socket
    import threading
    import time as t
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()

    def one(c):
        with c:
            ms = int(c.makefile().readline().split()[1])
            end, buf = t.time() + ms / 1000, b"\0" * 65536
            while t.time() < end:
                c.sendall(buf)

    def loop():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=one, args=(c,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return srv


def test_run_apcheck_measures_download_from_the_endpoint():
    from agent.poc_agent import run_apcheck
    srv = _fake_apcheck_server()
    try:
        mbps = run_apcheck(f"127.0.0.1:{srv.getsockname()[1]}", seconds=1.0, streams=2, warmup=0.2)
    finally:
        srv.close()
    assert mbps > 10   # loopback: anything real is far above this


def test_parse_apcheck_reply():
    from agent.poc_agent import parse_apcheck_reply
    assert parse_apcheck_reply(b"APCHECK! 5202 0 ACC-PC01") == (5202, False, "ACC-PC01")
    assert parse_apcheck_reply(b"APCHECK! 5202 1 my laptop") == (5202, True, "my laptop")
    assert parse_apcheck_reply(b"hello") is None


def test_single_mac_speed_job_uses_discovered_apcheck(monkeypatch):
    """One Mac runs Docker + agent: the app host is loopback, so a wired PC running APCheck.exe
    (endpoint mode) is found by broadcast and measured instead of refusing the test."""
    import argparse
    import agent.poc_agent as pa

    def loopback(a):
        raise SystemExit("iperf3 server localhost คือเครื่องนี้เอง")
    monkeypatch.setattr(pa, "iperf_server", loopback)
    monkeypatch.setattr(pa, "discover_apcheck", lambda: ("192.168.1.50:5202", "ACC-PC01"))
    monkeypatch.setattr(pa, "run_apcheck", lambda addr, seconds, streams, warmup=1.5: 456.0)
    monkeypatch.setattr(pa, "sample_wifi", lambda n: {"rssi": -55.0})
    posted = []
    monkeypatch.setattr(pa, "post", lambda a, body: posted.append(body) or len(posted))
    base = argparse.Namespace(port=5201, time=10, parallel=4, iperf3="iperf3", allow_local=False)
    job = {"id": 1, "project": "home-lab", "test": "iperf",
           "params": {"site": 1, "kind": "tput_10m", "repeat": 2, "samples": 1}}
    ok, msg, ids = pa.run_job("http://localhost:8080", job, base)
    assert ok, msg
    assert ids == [1, 2] and posted[0]["tput_mbps"] == 456.0
    assert posted[0]["extra"]["endpoint"] == "APCheck ACC-PC01 192.168.1.50:5202"
    assert "ACC-PC01" in msg
