#!/usr/bin/env python3
"""POC field agent — runs on the Wi-Fi client notebook (macOS or Windows), NOT in Docker.

Reads the notebook's live Wi-Fi link (RSSI / noise / channel / band), optionally runs
iperf3 against the checker's iperf3 server, and posts the result to the checker app.
Standard library only: copy this one file + install iperf3, nothing else.

  python poc_agent.py                       ← normal use: connect, then run every test from the web page
  python poc_agent.py show                                                  (no app needed)
  python poc_agent.py --app http://<checker-ip>:8080 --project <slug> grid  --site 1 --phase poc
  python poc_agent.py --app ... --project <slug> iperf --site 1 --kind tput_10m --label 10m-A --repeat 3
  python poc_agent.py --app ... --project <slug> wall  --site 2 --label W1 --side near
  python poc_agent.py --app ... --project <slug> wired-check               (run once on LAN cable)

The checker (Docker) must run on ANOTHER machine: iperf3 to your own machine never touches
Wi-Fi, so the agent refuses it.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from statistics import median

VERSION = "2.1"
CONFIG = Path.home() / ".poc_agent.json"


# ---------------------------------------------------------------- Wi-Fi readers

def parse_macos(text: str) -> dict:
    """`system_profiler SPAirPortDataType` → current link. Noise is reported on macOS."""
    m = re.search(r"Current Network Information:\s*\n\s*(.+?):\s*\n(.*?)(?:\n\s*Other Local Wi-Fi Networks:|\Z)",
                  text, re.S)
    if not m:
        return {}
    block = m.group(2)

    def field(name):
        f = re.search(rf"^\s*{re.escape(name)}:\s*(.+)$", block, re.M)
        return f.group(1).strip() if f else None

    out = {"ssid": m.group(1).strip(), "phy": field("PHY Mode"), "rssi_estimated": False}
    sn = re.search(r"(-?\d+)\s*dBm\s*/\s*(-?\d+)\s*dBm", field("Signal / Noise") or "")
    if sn and float(sn.group(1)) < 0:  # macOS intermittently reports "0 dBm" — not a real reading
        out["rssi"], out["noise"] = float(sn.group(1)), float(sn.group(2))
    ch = re.match(r"(\d+)\s*\(([\d.]+)GHz(?:,\s*(\d+)MHz)?", field("Channel") or "")
    if ch:
        out["channel"], out["band"] = int(ch.group(1)), f"{ch.group(2)} GHz"
        if ch.group(3):
            out["width_mhz"] = int(ch.group(3))
    if field("Transmit Rate"):
        out["tx_rate_mbps"] = float(field("Transmit Rate"))
    return out


def parse_windows(text: str) -> dict:
    """`netsh wlan show interfaces` (English Windows) → first connected interface.
    Windows gives no noise floor → SNR must come from the survey tool.
    'Rssi' exists on newer Windows 11 builds; otherwise RSSI is estimated from Signal %."""
    kv = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([^:]+?)\s*:\s*(.*)$", line)
        if m:
            key = m.group(1).strip().lower()
            if key == "name" and kv.get("state") == "connected":
                break  # second interface starts; keep the first connected one
            if key == "name":
                kv = {}
            kv[key] = m.group(2).strip()
    if kv.get("state") != "connected":
        return {}
    out = {"ssid": kv.get("ssid"), "bssid": kv.get("ap bssid") or kv.get("bssid"),
           "phy": kv.get("radio type"), "band": kv.get("band"), "rssi_estimated": False}
    if kv.get("channel", "").isdigit():
        out["channel"] = int(kv["channel"])
    if re.fullmatch(r"-?\d+", kv.get("rssi", "")):
        out["rssi"] = float(kv["rssi"])
    elif kv.get("signal", "").endswith("%"):
        out["rssi"] = int(kv["signal"].rstrip("%")) / 2 - 100
        out["rssi_estimated"] = True
    for k, dst in (("receive rate (mbps)", "rx_rate_mbps"), ("transmit rate (mbps)", "tx_rate_mbps")):
        try:
            out[dst] = float(kv[k])
        except (KeyError, ValueError):
            pass
    return out


_PHY = {1: "802.11a", 2: "802.11b", 3: "802.11g", 4: "802.11n", 5: "802.11ac", 6: "802.11ax", 7: "802.11be"}
_BAND = {1: "2 GHz", 2: "5 GHz", 3: "6 GHz"}           # CWChannelBand
_WIDTH = {1: 20, 2: 40, 3: 80, 4: 160, 5: 320}         # CWChannelWidth


def corewlan_link(rssi, noise, tx, phy, channel, band, width) -> dict:
    """CoreWLAN enums → the same keys parse_macos returns. SSID/BSSID need Location, so omitted."""
    if rssi >= 0:
        return {}
    out = {"phy": _PHY.get(phy), "rssi_estimated": False, "rssi": float(rssi), "noise": float(noise),
           "channel": channel, "band": _BAND.get(band)}
    if width in _WIDTH:
        out["width_mhz"] = _WIDTH[width]
    out["tx_rate_mbps"] = float(tx)
    return out


_cw = None


def _corewlan():
    """CoreWLAN through the Objective-C runtime with ctypes (stdlib only). ~6 ms per read vs
    0.7–5 s for system_profiler, and no bogus 0 dBm (measured on macOS 26.5, 21 Oct 2026)."""
    global _cw
    if _cw is None:
        import ctypes
        objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreWLAN.framework/CoreWLAN")
        objc.objc_getClass.restype = objc.sel_registerName.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.objc_autoreleasePoolPush.restype = ctypes.c_void_p
        objc.objc_autoreleasePoolPop.argtypes = [ctypes.c_void_p]
        addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        send = {t: ctypes.CFUNCTYPE(t, ctypes.c_void_p, ctypes.c_void_p)(addr)
                for t in (ctypes.c_void_p, ctypes.c_long, ctypes.c_double)}  # one prototype per return type

        def call(obj, sel, t=ctypes.c_void_p):
            return send[t](obj, objc.sel_registerName(sel.encode()))
        _cw = (objc, call, objc.objc_getClass(b"CWWiFiClient"), ctypes.c_long, ctypes.c_double)
    return _cw


def read_macos_corewlan() -> dict | None:
    """None = CoreWLAN unusable here (caller falls back to system_profiler); {} = not connected."""
    try:
        objc, call, cls, L, D = _corewlan()
    except OSError:
        return None
    if not cls:
        return None
    pool = objc.objc_autoreleasePoolPush()
    try:
        w = call(call(cls, "sharedWiFiClient"), "interface")
        if not w:
            return {}
        ch = call(w, "wlanChannel")
        return corewlan_link(rssi=call(w, "rssiValue", L), noise=call(w, "noiseMeasurement", L),
                             tx=call(w, "transmitRate", D), phy=call(w, "activePHYMode", L),
                             channel=call(ch, "channelNumber", L) if ch else 0,
                             band=call(ch, "channelBand", L) if ch else 0,
                             width=call(ch, "channelWidth", L) if ch else 0)
    finally:
        objc.objc_autoreleasePoolPop(pool)


def read_wifi() -> dict:
    system = platform.system()
    if system == "Darwin":
        fast = read_macos_corewlan()
        if fast is not None:
            return fast
        txt = subprocess.run(["system_profiler", "SPAirPortDataType"], capture_output=True, text=True).stdout
        return parse_macos(txt)
    if system == "Windows":
        txt = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace").stdout
        return parse_windows(txt)
    raise SystemExit(f"unsupported OS: {system} (macOS / Windows only)")


def sample_wifi(n: int, gap_s: float = 1.0) -> dict:
    """Median of n reads — one read is noisy, especially on Windows."""
    reads = []
    for _ in range(n * 4):  # invalid reads are skipped, so allow retries
        r = read_wifi()
        if r.get("rssi") is not None:
            reads.append(r)
            if len(reads) == n:
                break
        time.sleep(gap_s)
    if not reads:
        raise SystemExit("Wi-Fi not connected / RSSI unreadable")
    out = dict(reads[-1])
    out["rssi"] = median(r["rssi"] for r in reads)
    noises = [r["noise"] for r in reads if r.get("noise") is not None]
    if noises:
        out["noise"] = median(noises)
    out["samples"] = len(reads)
    return out


# ---------------------------------------------------------------- iperf3

def parse_iperf3(js: dict) -> float:
    if js.get("error"):
        raise RuntimeError(js["error"])
    return js["end"]["sum_received"]["bits_per_second"] / 1e6


def run_iperf3(server: str, port: int, seconds: int, parallel: int, reverse: bool, binary: str) -> float:
    cmd = [binary, "-c", server, "-p", str(port), "-t", str(seconds), "-P", str(parallel), "-J"]
    if reverse:
        cmd.append("-R")  # server → client = downlink, what criteria #5/#6 measure
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=seconds + 30)
    try:
        return parse_iperf3(json.loads(p.stdout))
    except json.JSONDecodeError:
        raise RuntimeError((p.stderr or p.stdout).strip()[:300])


# ---------------------------------------------------------------- APCheck.exe endpoint
# The same one-file APCheck.exe the customer uses (apcheck/), started in "เครื่องปลายทาง" mode on a
# wired PC, replaces `iperf3 -s`: nothing to install, and it answers a UDP broadcast so the agent
# finds it by itself. Protocol (apcheck/speed.go): TCP "DOWN <ms>\n" → bytes for <ms>, then close.

APCHECK_TCP, APCHECK_UDP = 5202, 5203


def parse_apcheck_reply(b: bytes):
    """b"APCHECK! <tcp_port> <on_wifi 0|1> <name>" → (port, on_wifi, name), else None."""
    f = b.decode(errors="replace").split(" ", 3)
    if len(f) != 4 or f[0] != "APCHECK!" or not f[1].isdigit():
        return None
    return int(f[1]), f[2] == "1", f[3]


def discover_apcheck(timeout: float = 1.5):
    """Broadcast for APCheck endpoints → ("ip:port", name) of the best one, or None.
    A wired endpoint beats one on Wi-Fi; this machine itself never counts (loopback)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.settimeout(timeout)
    try:
        s.sendto(b"APCHECK?", ("255.255.255.255", APCHECK_UDP))
        best, end = None, time.time() + timeout
        while time.time() < end:
            try:
                data, (ip, _) = s.recvfrom(256)
            except OSError:
                break
            r = parse_apcheck_reply(data)
            if not r or is_local_path(ip, r[0]):
                continue
            if best is None or (best[2] and not r[1]):
                best = (f"{ip}:{r[0]}", r[2], r[1])
        return best[:2] if best else None
    finally:
        s.close()


def apcheck_alive(host: str, timeout: float = 1.0) -> bool:
    try:
        socket.create_connection((host, APCHECK_TCP), timeout=timeout).close()
        return True
    except OSError:
        return False


def run_apcheck(addr: str, seconds: float, streams: int, warmup: float = 1.5) -> float:
    """Downlink Mbps from an APCheck endpoint: `streams` TCP streams, the first `warmup` s
    (slow-start) excluded — the same method APCheck itself uses."""
    host, port = addr.rsplit(":", 1)
    total, errors, lock = [0], [], threading.Lock()

    def pull(c):
        try:
            c.settimeout(seconds + 10)
            c.sendall(f"DOWN {int(seconds * 1000)}\n".encode())
            while True:
                n = len(c.recv(1 << 17))
                if not n:
                    return
                with lock:
                    total[0] += n
        except OSError as e:
            errors.append(e)
        finally:
            c.close()

    conns = [socket.create_connection((host, int(port)), timeout=3) for _ in range(streams)]
    threads = [threading.Thread(target=pull, args=(c,), daemon=True) for c in conns]
    for t in threads:
        t.start()
    time.sleep(warmup)
    with lock:
        warm_bytes, warm_t = total[0], time.time()
    for t in threads:
        t.join()
    if errors:
        raise RuntimeError(f"APCheck {addr}: {errors[0]}")
    secs = time.time() - warm_t
    if secs < seconds / 4:
        raise RuntimeError(f"APCheck {addr} ตัดการเชื่อมต่อเร็วผิดปกติ")
    return (total[0] - warm_bytes) * 8 / secs / 1e6


# ---------------------------------------------------------------- app client

def is_local_path(server: str, port: int) -> bool:
    """True when traffic to server would stay inside this machine (loopback or own IP)."""
    ip = socket.gethostbyname(server)
    if ip.startswith("127."):
        return True
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((ip, port))  # UDP connect only picks a route; nothing is sent
        return s.getsockname()[0] == ip
    finally:
        s.close()


def iperf_server(a) -> str:
    server = a.iperf_server or urllib.parse.urlparse(a.app).hostname
    if is_local_path(server, a.port) and not a.allow_local:
        raise SystemExit(f"iperf3 server {server} คือเครื่องนี้เอง — ข้อมูลวิ่ง loopback ไม่ผ่าน Wi-Fi ตัวเลขจะหลอก · "
                         "ใส่ IP เครื่องที่ต่อสาย LAN และรัน iperf3 -s ไว้ ที่ ตั้งค่าโปรเจกต์ → ทั่วไป → iperf3 server "
                         "(--allow-local ใช้ทดสอบโปรแกรมเท่านั้น)")
    return server


def post(a, body: dict) -> int:
    if not a.project:
        raise SystemExit("--project <slug> required (or set POC_PROJECT) — see the checker's project list")
    app = a.app
    url = f"{app.rstrip('/')}/api/p/{urllib.parse.quote(a.project)}/measurements"
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())["id"]
    except urllib.error.HTTPError as e:
        raise SystemExit(f"app rejected: {e.code} {e.read().decode()[:300]}")
    except urllib.error.URLError as e:
        raise SystemExit(f"cannot reach app {app}: {e.reason}")


def wifi_fields(w: dict) -> dict:
    return {"rssi": w.get("rssi"), "noise": w.get("noise"),
            "extra": {k: v for k, v in w.items() if k not in ("rssi", "noise")}}


def fmt(w: dict) -> str:
    est = " (est. from %)" if w.get("rssi_estimated") else ""
    snr = f" SNR {w['rssi'] - w['noise']:.0f} dB" if w.get("noise") is not None else ""
    return (f"RSSI {w.get('rssi')} dBm{est} · noise {w.get('noise')}{snr} · ch {w.get('channel')} "
            f"{w.get('band')} · {w.get('phy')}" + (f" · SSID {w['ssid']}" if w.get("ssid") not in (None, "<redacted>") else ""))


# ---------------------------------------------------------------- commands

def cmd_show(a):
    print(fmt(sample_wifi(a.samples)))


def measure_grid(a, label, distance):
    w = sample_wifi(a.samples)
    mid = post(a, {"site": a.site, "phase": a.phase, "kind": "grid", "label": label,
                   "distance_m": distance, "source": "agent", **wifi_fields(w)})
    return [mid], f"{label}: {fmt(w)}"


class PartialRun(Exception):
    """Some iperf runs were saved before one failed — the saved ones still count, so report their ids."""
    def __init__(self, message: str, ids: list[int]):
        super().__init__(message)
        self.ids = ids


def speed_target(a):
    """("iperf3", server) as before; ("apcheck", (addr, name)) when the only iperf3 target would be
    this machine itself (one Mac runs Docker + agent) and an APCheck endpoint answers."""
    try:
        return "iperf3", iperf_server(a)
    except SystemExit as e:
        if a.iperf_server or a.uplink:
            raise
        ep = discover_apcheck()
        if not ep:
            raise SystemExit("ยังไม่มีเครื่องปลายทางที่ต่อสาย LAN (เครื่องนี้เองใช้ไม่ได้ — loopback ไม่ผ่าน Wi-Fi) · "
                             "ง่ายสุด: เปิด APCheck.exe บน PC ที่ต่อสาย → กด เครื่องปลายทาง แล้วกดทดสอบใหม่ "
                             "(agent หาเจอเอง) · หรือใส่ IP เครื่องที่รัน iperf3 -s ที่ ตั้งค่าโปรเจกต์ → ทั่วไป → "
                             "iperf3 server") from None
        return "apcheck", ep


def measure_iperf(a, on_run=print):
    tool, target = speed_target(a)
    ids, runs = [], []
    for n in range(1, a.repeat + 1):
        w = sample_wifi(a.samples)
        try:
            if tool == "apcheck":
                mbps = run_apcheck(target[0], a.time, a.parallel)
            else:
                mbps = run_iperf3(target, a.port, a.time, a.parallel, not a.uplink, a.iperf3)
        except Exception as e:
            if not ids and tool == "iperf3" and not a.uplink and apcheck_alive(target):
                # the IP in ตั้งค่า runs APCheck.exe, not iperf3 -s → use it
                tool, target = "apcheck", (f"{target}:{APCHECK_TCP}", target)
                mbps = run_apcheck(target[0], a.time, a.parallel)
            elif not ids:
                raise
            else:
                raise PartialRun(f"บันทึกแล้ว {len(ids)}/{a.repeat} รอบ ({' / '.join(f'{m:.0f}' for m in runs)} Mbps) "
                                 f"แล้วรอบที่ {n} ล้มเหลว: {e}", ids)
        body = {"site": a.site, "phase": a.phase, "kind": a.kind, "label": a.label,
                "tput_mbps": round(mbps, 1), "distance_m": a.distance, "source": "agent", **wifi_fields(w)}
        if tool == "apcheck":
            body["extra"]["endpoint"] = f"APCheck {target[1]} {target[0]}"
        ids.append(post(a, body))
        runs.append(mbps)
        on_run(f"  run {n}/{a.repeat}: {mbps:.0f} Mbps · {fmt(w)}")
    via = f" · ปลายทาง APCheck {target[1]}" if tool == "apcheck" else ""
    return ids, f"{a.kind}: " + " / ".join(f"{m:.0f}" for m in runs) + f" Mbps · มัธยฐาน {median(runs):.0f}{via}"


def measure_wall(a):
    w = sample_wifi(a.samples)
    body = {"site": a.site, "phase": a.phase, "kind": "wall", "label": a.label, "source": "agent",
            **wifi_fields(w)}
    body["extra"]["side"] = a.side
    return [post(a, body)], f"{a.label} {a.side}: {fmt(w)}"


def cmd_grid(a):
    print(f"grid · site {a.site} · phase {a.phase} — Enter = measure, q = quit. Stand at 1.2 m.")
    i = 1
    while True:
        label = input(f"\npoint label [G{i:02d}] (q quit): ").strip()
        if label.lower() == "q":
            break
        dist = input("distance from AP in m (blank = skip): ").strip()
        ids, text = measure_grid(a, label or f"G{i:02d}", float(dist) if dist else None)
        print(f"  #{ids[0]} {text}")
        i += 1


def cmd_iperf(a):
    measure_iperf(a)


def cmd_wall(a):
    ids, text = measure_wall(a)
    print(f"  #{ids[0]} {text}")


def cmd_wired(a):
    server = iperf_server(a)
    mbps = run_iperf3(server, a.port, a.time, a.parallel, True, a.iperf3)
    mid = post(a, {"site": 1, "phase": "poc", "kind": "wired_check", "label": "LAN path check",
                       "tput_mbps": round(mbps, 1), "source": "agent"})
    verdict = "OK" if mbps >= 900 else "TOO LOW — iperf3 server path can't prove 300 Mbps over Wi-Fi"
    print(f"  #{mid} wired {mbps:.0f} Mbps → {verdict}")


# ---------------------------------------------------------------- connect mode

def http_json(url: str, body=None, timeout: float = 10):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def job_args(app: str, job: dict, base) -> argparse.Namespace:
    """Turn a job from the web page into the same args the CLI commands use."""
    p = job["params"]
    return argparse.Namespace(
        app=app, project=job["project"], samples=p.get("samples", 3), site=p["site"], phase=p.get("phase", "poc"),
        label=p.get("label"), distance=p.get("distance_m"), side=p.get("side"), kind=p.get("kind"),
        repeat=p.get("repeat", 3), iperf_server=p.get("iperf_server"), port=base.port, time=base.time, parallel=base.parallel,
        uplink=False, iperf3=base.iperf3, allow_local=base.allow_local)


def run_job(app: str, job: dict, base) -> tuple[bool, str, list[int]]:
    a = job_args(app, job, base)
    try:
        if job["test"] == "grid":
            ids, text = measure_grid(a, a.label or "G", a.distance)
        elif job["test"] == "iperf":
            ids, text = measure_iperf(a, on_run=lambda line: print(line, flush=True))
        elif job["test"] == "wall":
            ids, text = measure_wall(a)
        else:
            return False, f"ไม่รู้จักการทดสอบ {job['test']}", []
        return True, text, ids
    except PartialRun as e:
        return False, str(e)[:400], e.ids
    except (Exception, SystemExit) as e:   # guards raise SystemExit with a readable message
        return False, str(e)[:400], []


def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return {}


def ask_app(default: str | None) -> str:
    while True:
        hint = f" [{default}]" if default else ""
        url = input(f"ที่อยู่ AP Checker เช่น http://192.168.1.20:8080{hint}: ").strip() or default
        if not url:
            continue
        url = url if url.startswith("http") else "http://" + url
        if ":" not in url.split("//", 1)[1]:
            url += ":8080"
        try:
            http_json(url.rstrip("/") + "/api/health", timeout=5)
            return url.rstrip("/")
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(f"  ติดต่อ {url} ไม่ได้ ({e}) — ลองใหม่")


LOCK_PORT = 52011


def single_instance(port: int = LOCK_PORT):
    """Hold a localhost port as a per-machine lock; None if another agent already holds it.
    Two agents share the id in ~/.poc_agent.json, so the server would see one agent flip-flop
    and fail every job ("restart ระหว่างทดสอบ"). The OS frees the port when the process dies."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        s.listen(1)
        return s
    except OSError:
        s.close()
        return None


def cmd_connect(a):
    lock = single_instance()
    if lock is None:
        print("agent เปิดอยู่แล้วบนเครื่องนี้ (อีกหน้าต่างหนึ่ง) — ใช้ตัวนั้นได้เลย ไม่ต้องเปิดซ้ำ", flush=True)
        return
    cfg = load_config()
    app = (a.app or "").rstrip("/") or cfg.get("app")
    if not app or a.setup:
        app = ask_app(cfg.get("app"))
    aid = cfg.get("id") or f"{socket.gethostname().split('.')[0][:20]}-{uuid.uuid4().hex[:6]}"
    try:
        CONFIG.write_text(json.dumps({"app": app, "id": aid}))
    except OSError:
        pass
    print(f"\nเชื่อมกับ {app} แล้ว · เครื่องนี้ชื่อ {aid}\nเปิดหน้าเว็บ → โปรเจกต์ → ทดสอบ แล้วกดเริ่มจากหน้าเว็บได้เลย  (Ctrl+C = ปิด)\n", flush=True)
    state = {"running": None}

    def worker(job):
        print(f"▶ งาน #{job['id']} {job['test']} · {job['project']} จุด {job['params'].get('site')}", flush=True)
        ok, msg, ids = run_job(app, job, a)
        print(("  ✓ " if ok else "  ✗ ") + msg, flush=True)
        try:
            http_json(f"{app}/api/jobs/{job['id']}/result", {"ok": ok, "message": msg, "measurement_ids": ids})
        finally:
            state["running"] = None

    live = {"wifi": {}, "fresh": False}

    def reader():
        """Feed the web gauge ~2×/s. Only the system_profiler fallback (0.7–5 s per read, bogus
        0 dBm) runs back-to-back. Paused while a job samples."""
        while True:
            if state["running"] is not None:
                time.sleep(0.5)
                continue
            try:
                w = read_wifi()
            except Exception:
                w = {}
            if w.get("rssi") is not None:
                live.update(wifi=w, fresh=True)
            elif not live["fresh"]:
                live["wifi"] = {k: v for k, v in w.items() if k not in ("rssi", "noise")}
            if platform.system() == "Windows" or _cw:
                time.sleep(0.5)   # netsh / CoreWLAN are fast; no need to spin

    threading.Thread(target=reader, daemon=True).start()
    offline = False
    while True:
        # send RSSI only when a new good read arrived, so the server's "age" stays honest
        w = live["wifi"] if live["fresh"] else {k: v for k, v in live["wifi"].items() if k not in ("rssi", "noise")}
        live["fresh"] = False
        try:
            r = http_json(f"{app}/api/agents/{urllib.parse.quote(aid)}/heartbeat",
                          {"hostname": socket.gethostname().split(".")[0], "os": platform.system(),
                           "version": VERSION, "running": state["running"], "wifi": w})
            if offline:
                print("เชื่อมต่อได้อีกครั้ง", flush=True)
            offline = False
        except (urllib.error.URLError, OSError, ValueError):
            if not offline:
                print(f"ติดต่อ {app} ไม่ได้ — จะลองต่อเรื่อย ๆ", flush=True)
            offline = True
            time.sleep(3)
            continue
        job = r.get("job")
        if job and state["running"] is None:
            state["running"] = job["id"]
            threading.Thread(target=worker, args=(job,), daemon=True).start()
        time.sleep(1)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--app", help="checker URL (connect mode remembers it)")
    p.add_argument("--project", default=os.environ.get("POC_PROJECT"), help="project slug (or env POC_PROJECT)")
    p.add_argument("--samples", type=int, default=3, help="Wi-Fi reads per point (median)")
    sub = p.add_subparsers(dest="cmd")

    def common(sp):
        sp.add_argument("--site", type=int, required=True)
        sp.add_argument("--phase", choices=["baseline", "poc"], default="poc")

    def iperf_opts(sp):
        sp.add_argument("--iperf-server", help="default: same host as --app")
        sp.add_argument("--port", type=int, default=5201)
        sp.add_argument("--time", type=int, default=10)
        sp.add_argument("--parallel", type=int, default=4)
        sp.add_argument("--iperf3", default=shutil.which("iperf3") or "iperf3", help="path to iperf3 binary")
        sp.add_argument("--allow-local", action="store_true", help="software self-test only: allow loopback")

    sp = sub.add_parser("connect", help="default: stay connected, run tests sent from the web page")
    iperf_opts(sp)
    sp.add_argument("--setup", action="store_true", help="ask for the checker address again")
    sp.set_defaults(fn=cmd_connect)
    sub.add_parser("show").set_defaults(fn=cmd_show)
    sp = sub.add_parser("grid"); common(sp); sp.set_defaults(fn=cmd_grid)
    sp = sub.add_parser("iperf"); common(sp); iperf_opts(sp)
    sp.add_argument("--kind", required=True, help="the project's tput kind, e.g. tput_10m / tput_edge")
    sp.add_argument("--label")
    sp.add_argument("--distance", type=float)
    sp.add_argument("--repeat", type=int, default=3)
    sp.add_argument("--uplink", action="store_true", help="client → server instead of downlink")
    sp.set_defaults(fn=cmd_iperf)
    sp = sub.add_parser("wall"); common(sp)
    sp.add_argument("--label", required=True, help="same label for the near/far pair")
    sp.add_argument("--side", choices=["near", "far"], required=True)
    sp.set_defaults(fn=cmd_wall)
    sp = sub.add_parser("wired-check"); iperf_opts(sp); sp.set_defaults(fn=cmd_wired)

    argv = sys.argv[1:] if argv is None else argv
    if not any(x in sub.choices for x in argv):
        argv = [*argv, "connect"]          # double-click / no command → connect mode
    a = p.parse_args(argv)
    if a.fn is not cmd_connect:
        a.app = (a.app or load_config().get("app") or "http://localhost:8080").rstrip("/")
    a.fn(a)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
