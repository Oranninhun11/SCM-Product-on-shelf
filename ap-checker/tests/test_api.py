import io
import shutil
from pathlib import Path

import pytest
from openpyxl import load_workbook

REPO_PROJECTS = Path(__file__).parents[1] / "projects"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    shutil.copytree(REPO_PROJECTS, tmp_path / "projects")
    monkeypatch.setenv("POC_PROJECTS", str(tmp_path / "projects"))
    monkeypatch.setenv("POC_DATA", str(tmp_path / "data"))
    import importlib

    from app import projects
    projects._conns.clear()
    projects._monitors.clear()
    from app import main
    importlib.reload(main)
    monkeypatch.setattr(projects, "start_all", lambda: None)   # no live pings / SSH in tests
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        yield c
    projects._conns.clear()


SA = "/api/p/siam-aisin-fac5"
HOME = "/api/p/home-lab"


def test_both_shipped_projects_are_valid(client):
    ps = {p["slug"]: p for p in client.get("/api/projects").json()}
    assert {"siam-aisin-fac5", "home-lab"} <= set(ps)   # Oran's own projects live here too
    assert ps["siam-aisin-fac5"]["errors"] == [] and ps["home-lab"]["errors"] == []
    assert ps["home-lab"]["monitor"] == "ping"


def test_post_score_export_delete(client):
    for v in (-55, -60):
        assert client.post(f"{SA}/measurements", json={"site": 1, "kind": "grid", "rssi": v, "noise": -92}).status_code == 200
    c1 = next(r for r in client.get(f"{SA}/results").json()["ap"] if r["no"] == 1 and r["site"] == 1)
    assert c1["status"] == "PASS"

    x = client.get(f"{SA}/export.xlsx")
    assert x.status_code == 200
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames == ["สรุปผล AP", "สรุปผล ISE", "ข้อมูลวัด", "เหตุการณ์ controller", "AP snapshots"]
    assert wb["สรุปผล AP"].cell(row=4, column=6).value == "ผ่าน"

    mid = client.get(f"{SA}/measurements").json()[0]["id"]
    assert client.delete(f"{SA}/measurements/{mid}").status_code == 200
    assert client.delete(f"{SA}/measurements/{mid}").status_code == 404


def test_projects_do_not_see_each_others_data(client):
    client.post(f"{SA}/measurements", json={"site": 3, "kind": "grid", "rssi": -50})
    assert client.get(f"{HOME}/measurements").json() == []
    client.post(f"{HOME}/measurements", json={"site": 1, "kind": "grid", "rssi": -70})
    assert len(client.get(f"{SA}/measurements").json()) == 1
    home = client.get(f"{HOME}/results").json()
    assert next(r for r in home["ap"] if r["no"] == 1 and r["site"] == 1)["status"] == "FAIL"
    assert home["ise"] == []
    assert client.get(f"{HOME}/export.xlsx").status_code == 200    # project without ISE still exports


def test_rejects_bad_input(client):
    assert client.post(f"{HOME}/measurements", json={"site": 3, "kind": "grid"}).status_code == 422   # home has 2 sites
    assert client.post(f"{SA}/measurements", json={"site": 1, "kind": "Bad Kind"}).status_code == 422
    assert client.get("/api/p/nope/results").status_code == 404
    assert client.get("/api/p/..%2F..%2Fetc/results").status_code == 404


def test_clone_new_project_never_inherits_controller(client):
    r = client.post("/api/projects", json={"source": "siam-aisin-fac5", "slug": "cgh-wifi-2027", "name": "CGH Wi-Fi"})
    assert r.status_code == 200
    cfg = client.get("/api/p/cgh-wifi-2027/config").json()
    assert cfg["name"] == "CGH Wi-Fi" and cfg["monitor"]["type"] == "none" and cfg["_errors"] == []
    assert len(cfg["criteria"]) == 11
    assert client.post("/api/projects", json={"source": "home-lab", "slug": "cgh-wifi-2027", "name": "x"}).status_code == 400
    assert client.post("/api/projects", json={"source": "home-lab", "slug": "Bad Slug", "name": "x"}).status_code == 400


def test_broken_project_json_reports_instead_of_crashing(client, tmp_path):
    d = tmp_path / "projects" / "broken"
    d.mkdir()
    (d / "project.json").write_text('{"name":"b","measure_window":{"end":"2026-12-01"},"sites":[{"id":1,"name":"x"}],'
                                    '"criteria":[{"no":1,"type":"rssi_typo","sites":[1]}]}', encoding="utf-8")
    p = next(p for p in client.get("/api/projects").json() if p["slug"] == "broken")
    assert "rssi_typo" in p["errors"][0]
    r = client.get("/api/p/broken/results")
    assert r.status_code == 422 and "rssi_typo" in r.json()["detail"]


def test_settings_walk_guard_and_ui(client):
    client.put(f"{SA}/settings", json={"ap_site": {"SA-POC-F1": 3}})
    assert client.get(f"{SA}/settings").json() == {"ap_site": {"SA-POC-F1": 3}}
    assert client.get(f"{HOME}/settings").json() == {"ap_site": {}}
    assert client.post(f"{SA}/monitor/poll").status_code == 400          # no host configured yet
    assert "<title>AP Checker</title>" in client.get("/").text
    assert client.get("/app.js").status_code == 200 and client.get("/vendor/lucide.min.js").status_code == 200
    assert "def is_local_path" in client.get("/agent/poc_agent.py").text


def test_settings_page_save_validates_and_keeps_backup(client, tmp_path):
    cfg = client.get(f"{HOME}/config").json()
    cfg["sites"].append({"id": 3, "name": "ห้องนอน", "ap_model": "", "height": ""})
    cfg["criteria"][0]["sites"] = [1, 2, 3]
    cfg["criteria"][0]["min_dbm"] = -67
    r = client.put(f"{HOME}/config", json=cfg)
    assert r.status_code == 200
    saved = client.get(f"{HOME}/config").json()
    assert len(saved["sites"]) == 3 and saved["criteria"][0]["min_dbm"] == -67 and saved["_errors"] == []
    assert (tmp_path / "projects" / "home-lab" / "project.json.bak").is_file()

    cfg["criteria"][0]["sites"] = [9]
    bad = client.put(f"{HOME}/config", json=cfg)
    assert bad.status_code == 422 and "[9]" in bad.json()["detail"]
    assert client.get(f"{HOME}/config").json()["criteria"][0]["sites"] == [1, 2, 3]   # bad save didn't land


def test_new_project_gets_slug_from_name(client):
    r = client.post("/api/projects", json={"source": "home-lab", "name": "CGH Wi-Fi 2027", "customer": "CGH"})
    assert r.json()["slug"] == "cgh-wi-fi-2027"
    thai = client.post("/api/projects", json={"source": "home-lab", "name": "โรงพยาบาล"}).json()["slug"]
    assert thai.startswith("project-")
    p = next(p for p in client.get("/api/projects").json() if p["slug"] == "cgh-wi-fi-2027")
    assert p["summary"] and p["total"] > 0 and p["measurements"] == 0


def test_web_job_to_agent_round_trip(client):
    from app import agents
    agents.reset()
    assert client.post(f"{HOME}/jobs", json={"agent_id": "nb", "test": "grid", "site": 1}).status_code == 404
    client.post("/api/agents/nb/heartbeat", json={"hostname": "MacBook", "os": "Darwin", "wifi": {"rssi": -58, "noise": -82}})
    assert client.get("/api/agents").json()[0]["online"] is True
    assert client.post(f"{HOME}/jobs", json={"agent_id": "nb", "test": "iperf", "site": 1, "kind": "nope"}).status_code == 422
    assert client.post(f"{HOME}/jobs", json={"agent_id": "nb", "test": "wall", "site": 2}).status_code == 422
    job = client.post(f"{HOME}/jobs", json={"agent_id": "nb", "test": "grid", "site": 1, "label": "G01"}).json()
    got = client.post("/api/agents/nb/heartbeat", json={"wifi": {}}).json()["job"]
    assert got["id"] == job["id"] and got["project"] == "home-lab" and got["params"]["label"] == "G01"
    client.post(f"/api/jobs/{job['id']}/result", json={"ok": True, "message": "G01: -58 dBm", "measurement_ids": [1]})
    assert client.get(f"{HOME}/jobs").json()[0]["status"] == "done"
    assert client.get(f"{SA}/jobs").json() == []
    agents.reset()


def test_agent_zip_has_launchers(client):
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(client.get("/agent/ap-checker-agent.zip").content))
    names = {i.filename: i for i in z.infolist()}
    assert set(names) == {"ap-checker-agent/poc_agent.py", "ap-checker-agent/start_agent.command", "ap-checker-agent/start_agent.bat"}
    assert (names["ap-checker-agent/start_agent.command"].external_attr >> 16) & 0o111     # executable on macOS
    assert b"\r\n" in z.read("ap-checker-agent/start_agent.bat")


def test_ui_files_are_revalidated_api_is_not_forced(client):
    assert client.get("/app.js").headers["cache-control"] == "no-cache"
    assert "cache-control" not in client.get("/api/health").headers


def test_iperf_job_carries_project_iperf_server(client):
    from app import agents
    agents.reset()
    client.post("/api/agents/nb/heartbeat", json={"hostname": "MacBook", "wifi": {}})
    kind = next(c["kind"] for c in client.get(f"{HOME}/config").json()["criteria"] if c["type"] == "tput_min")
    job = lambda: client.post(f"{HOME}/jobs", json={"agent_id": "nb", "test": "iperf", "site": 1, "kind": kind}).json()
    assert job()["params"]["iperf_server"] is None            # not set → agent falls back to the app host
    cfg = client.get(f"{HOME}/config").json()
    cfg["iperf_server"] = " 192.168.1.50 "
    assert client.put(f"{HOME}/config", json=cfg).status_code == 200
    assert job()["params"]["iperf_server"] == "192.168.1.50"
    agents.reset()


def test_ap_cannot_be_assigned_to_a_site_that_does_not_exist(client):
    assert client.put(f"{HOME}/settings", json={"ap_site": {"HOME-AP": 99}}).status_code == 422
    assert client.put(f"{HOME}/settings", json={"ap_site": {"HOME-AP": 1}}).status_code == 200
