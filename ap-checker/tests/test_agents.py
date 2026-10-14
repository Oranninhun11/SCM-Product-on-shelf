import pytest

from app import agents


@pytest.fixture(autouse=True)
def clean():
    agents.reset()
    yield
    agents.reset()


def hb(aid="nb1", t=100.0, running=None, rssi=-60):
    return agents.heartbeat(aid, {"hostname": "ThinkPad", "os": "Windows", "running": running,
                                  "wifi": {"rssi": rssi, "noise": -90}}, now=t)


def test_job_round_trip():
    assert hb() is None
    job = agents.create_job("home-lab", "nb1", "grid", {"site": 1, "label": "G01"}, now=101)
    got = hb(t=102)
    assert got == {"id": job["id"], "project": "home-lab", "test": "grid", "params": {"site": 1, "label": "G01"}}
    assert agents.JOBS[job["id"]]["status"] == "running"
    assert hb(t=103, running=job["id"]) is None             # busy: no second job handed out
    agents.finish_job(job["id"], True, "G01 −58 dBm", [7], now=104)
    assert agents.jobs_for("home-lab")[0]["status"] == "done"
    assert agents.list_agents(now=104)[0]["busy"] is None


def test_jobs_are_served_in_order_one_at_a_time():
    hb()
    j1 = agents.create_job("p", "nb1", "grid", {}, now=1)
    j2 = agents.create_job("p", "nb1", "iperf", {}, now=2)
    assert hb(t=3)["id"] == j1["id"]
    agents.finish_job(j1["id"], True, "", [], now=4)
    assert hb(t=5)["id"] == j2["id"]


def test_agent_restart_mid_job_fails_that_job():
    hb()
    j = agents.create_job("p", "nb1", "iperf", {}, now=1)
    hb(t=2)                                   # job handed out
    hb(t=3, running=None)                     # agent came back without it
    assert agents.JOBS[j["id"]]["status"] == "error"
    assert "restart" in agents.JOBS[j["id"]]["message"]


def test_online_flag_and_live_history():
    for i, r in enumerate((-60, -61, -59)):
        hb(t=100 + i, rssi=r)
    a = agents.list_agents(now=103)[0]
    assert a["online"] is True and a["history"] == [-60, -61, -59] and a["wifi"]["rssi"] == -59
    assert agents.list_agents(now=100 + agents.ONLINE_S + 5)[0]["online"] is False


def test_job_for_unknown_agent():
    with pytest.raises(KeyError):
        agents.create_job("p", "ghost", "grid", {})


def test_glitch_read_keeps_last_good_rssi_but_reports_age():
    hb(t=100, rssi=-58)
    agents.heartbeat("nb1", {"wifi": {"rssi": None, "channel": 36, "ssid": "SA-POC"}}, now=101)   # macOS 0 dBm read
    a = agents.list_agents(now=101)[0]
    assert a["wifi"]["rssi"] == -58 and a["wifi"]["channel"] == 36 and a["rssi_age"] == 1
    agents.heartbeat("nb1", {"wifi": {}}, now=130)                                               # Wi-Fi really gone
    assert agents.list_agents(now=130)[0]["rssi_age"] == 30


def test_job_of_a_vanished_notebook_does_not_stay_running_forever():
    hb()
    job = agents.create_job("home-lab", "nb1", "grid", {"site": 1}, now=101)
    hb(t=102)                                               # notebook takes the job, then sleeps / crashes
    queued = agents.create_job("home-lab", "nb1", "grid", {"site": 2}, now=103)
    later = 102 + agents.JOB_LOST_S + 1
    js = {j["id"]: j for j in agents.jobs_for("home-lab", now=later)}
    assert js[job["id"]]["status"] == "error" and js[queued["id"]]["status"] == "error"
    assert agents.list_agents(now=later)[0]["busy"] is None
    agents.finish_job(job["id"], True, "late but measured", [9], now=later + 5)   # it came back: result still wins
    assert agents.jobs_for("home-lab", now=later + 5)[-1]["status"] == "done"


def test_running_job_survives_short_heartbeat_gap():
    hb()
    job = agents.create_job("home-lab", "nb1", "iperf", {"site": 1}, now=101)
    hb(t=102)
    assert agents.jobs_for("home-lab", now=102 + agents.ONLINE_S + 5)[0]["status"] == "running"
