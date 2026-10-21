/* AP Checker — single-page app. Routes:
 *   #/                         projects home
 *   #/p/<slug>/<page>?a=b      project workspace (overview · test · criteria · aps · data · report · settings)
 */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (n, cls = "") => `<i data-lucide="${n}" class="${cls}"></i>`;
const icons = () => window.lucide && lucide.createIcons();

const ST = { PASS: "ผ่าน", FAIL: "ไม่ผ่าน", RUNNING: "กำลังวัด", RECORD: "บันทึกค่า", PENDING: "รอข้อมูล" };
const ST_COLOR = { PASS: "#22c55e", FAIL: "#ef4444", RUNNING: "#f59e0b", RECORD: "#3b82f6", PENDING: "#e4e4e7" };
const ST_ORDER = ["PASS", "FAIL", "RUNNING", "RECORD", "PENDING"];
const badge = s => `<span class="badge ${s}">${ST[s] || s}</span>`;

const PAGES = [
  ["overview", "ภาพรวม", "layout-dashboard"],
  ["test", "ทดสอบ", "radio-tower"],
  ["criteria", "ผลตามเกณฑ์", "list-checks"],
  ["aps", "Access Points", "router"],
  ["data", "ข้อมูลที่วัด", "table-2"],
  ["report", "รายงาน", "file-text"],
  ["settings", "ตั้งค่าโปรเจกต์", "settings"],
];

// criterion types → what the settings page edits and how the target text reads
const TYPES = {
  rssi_min: { name: "RSSI ขั้นต่ำ", p: [["min_dbm", "dBm", -65]], target: c => `≥ ${c.min_dbm} dBm` },
  snr_min: { name: "SNR ขั้นต่ำ", p: [["min_db", "dB", 25]], target: c => `≥ ${c.min_db} dB` },
  radius: { name: "รัศมีครอบคลุม (บันทึกค่า)", p: [["min_dbm", "ที่ dBm", -65]], target: () => "บันทึก (m)" },
  wall_loss: { name: "ลดทอนผ่านผนัง (บันทึกค่า)", p: [], target: () => "บันทึก (dB)" },
  tput_min: { name: "Throughput ขั้นต่ำ", p: [["kind", "ชื่อชุดวัด", "tput_new", "text"], ["min_mbps", "Mbps", 300]], target: c => `≥ ${c.min_mbps} Mbps` },
  clients_retry: { name: "Client พร้อมกัน + retry", p: [["clients_min", "เครื่อง ≥", 25], ["retry_max_pct", "retry ≤ %", 10]], target: c => `≥ ${c.clients_min} เครื่อง · retry ≤ ${c.retry_max_pct}%` },
  walk: { name: "Walk test ไม่หลุด", p: [["drop_gap_ms", "หลุดเมื่อขาด ≥ ms", 1000]], target: () => "ไม่หลุด ตลอดรอบเดิน" },
  device_compat: { name: "อุปกรณ์เชื่อมได้ครบ", p: [], target: () => "ครบทุกรุ่น" },
  stability: { name: "AP เสถียร (จาก monitor)", p: [], target: () => "ไม่ reboot / ไม่หลุด" },
  compare: { name: "ก่อน vs หลัง", p: [["refs", "เทียบข้อ เช่น 1,2,5", "", "refs"]], target: c => `เท่าหรือดีกว่า ข้อ ${(c.refs || []).join(" · ")}` },
};

const S = { projects: [], slug: null, cfg: null, res: null, ms: [], agents: [], timers: [], edit: null, t: null };

// ---------------------------------------------------------------- utils
async function api(path, opt = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opt });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : body.detail ? JSON.stringify(body.detail) : `HTTP ${r.status}`);
  return body;
}
const papi = (p, opt) => api(`/api/p/${encodeURIComponent(S.slug)}${p}`, opt);
const post = (p, body) => papi(p, { method: "POST", body: JSON.stringify(body) });

let toastT;
function toast(text, err = false) {
  const t = $("#toast");
  t.textContent = text; t.className = "toast show" + (err ? " err" : "");
  clearTimeout(toastT); toastT = setTimeout(() => t.className = "toast", 3200);
}
function every(ms, fn) { fn(); S.timers.push(setInterval(fn, ms)); }
function clearTimers() { S.timers.forEach(clearInterval); S.timers = []; }
const fmtTs = ts => ts ? new Date(ts).toLocaleString("th-TH", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "-";
const ago = t => { const s = Math.round(Date.now() / 1000 - t); return s < 60 ? `${s} วิ.ที่แล้ว` : `${Math.round(s / 60)} นาทีที่แล้ว`; };
const siteName = id => S.cfg?.sites.find(s => s.id === id)?.name ?? `จุด ${id}`;
const crits = t => (S.cfg?.criteria || []).filter(c => c.type === t);
const rssiMin = () => crits("rssi_min")[0]?.min_dbm ?? -65;
const online = () => S.agents.filter(a => a.online);

function route() {
  const [path, q] = location.hash.replace(/^#/, "").split("?");
  const parts = path.split("/").filter(Boolean);
  return { slug: parts[0] === "p" ? parts[1] : null, page: parts[2] || "overview", q: Object.fromEntries(new URLSearchParams(q || "")) };
}
const go = (page, q) => { location.hash = `#/p/${S.slug}/${page}${q ? "?" + new URLSearchParams(q) : ""}`; };

function statusBar(summary, total) {
  return `<div class="bar">${ST_ORDER.map(s => summary?.[s] ? `<span style="width:${100 * summary[s] / total}%;background:${ST_COLOR[s]}" title="${ST[s]} ${summary[s]}"></span>` : "").join("")}</div>`;
}

// ---------------------------------------------------------------- render
async function render() {
  clearTimers();
  if (!S.agentsLoaded) { S.agents = await api("/api/agents").catch(() => []); S.agentsLoaded = true; }
  const r = route();
  if (!r.slug) return renderHome();
  if (S.slug !== r.slug || !S.cfg) {
    S.slug = r.slug; S.t = null; S.edit = null;
    try { S.cfg = await papi("/config"); }
    catch (e) { S.slug = null; S.cfg = null; location.hash = "#/"; return toast(e.message, true); }
  }
  renderShell(r.page);
  const fn = { overview: pageOverview, test: pageTest, criteria: pageCriteria, aps: pageAps, data: pageData, report: pageReport, settings: pageSettings }[r.page] || pageOverview;
  try { await fn($("#page"), r.q); } catch (e) { $("#page").innerHTML = `<div class="alert err">${icon("alert-triangle")}<div>${esc(e.message)}</div></div>`; }
  icons();
}

function agentPill() {
  const on = online();
  return `<a class="btn btn-outline btn-sm" href="#/p/${esc(S.slug)}/test" title="notebook (agent)">
    <span class="dot ${on.length ? "on" : "off"}"></span>${on.length ? `notebook ${on.length} เครื่องออนไลน์` : "ไม่มี notebook"}</a>`;
}

function renderShell(page) {
  const title = PAGES.find(p => p[0] === page)?.[1] || "";
  const failN = S.res ? S.res.summary.FAIL || 0 : 0;
  $("#app").innerHTML = `
  <div class="shell">
    <div class="backdrop" id="bd"></div>
    <aside class="side" id="side">
      <div class="brand"><div class="logo">${icon("wifi")}</div><div>AP Checker<small>SCM Technologies</small></div></div>
      <div class="side-body">
        <a class="back" href="#/">${icon("chevron-left")} โปรเจกต์ทั้งหมด</a>
        <div class="proj-block"><div class="n">${esc(S.cfg.name)}</div><div class="c">${esc(S.cfg.customer || "")} · ${esc(S.cfg.measure_window?.start)} → ${esc(S.cfg.measure_window?.end)}</div></div>
        ${PAGES.map(([id, label, ic]) => `<a class="nav-item ${id === page ? "active" : ""}" href="#/p/${esc(S.slug)}/${id}">${icon(ic)}${label}${id === "criteria" && failN ? `<span class="cnt">${failN}</span>` : ""}</a>`).join("")}
      </div>
      <div class="side-foot" id="sideAgent"></div>
    </aside>
    <div class="wrap">
      <header class="top">
        <button class="btn btn-ghost btn-icon menu-btn" id="menu" aria-label="เมนู">${icon("menu")}</button>
        <h1>${title}</h1>
        <div class="right noprint"><span id="pill">${agentPill()}</span>
          <a class="btn btn-outline btn-sm" href="/api/p/${esc(S.slug)}/export.xlsx">${icon("download")}<span>Export</span></a></div>
      </header>
      <main><div class="page" id="page"><div class="muted">กำลังโหลด…</div></div></main>
    </div>
  </div>`;
  const close = () => { $("#side").classList.remove("open"); $("#bd").classList.remove("open"); };
  $("#menu").onclick = () => { $("#side").classList.add("open"); $("#bd").classList.add("open"); };
  $("#bd").onclick = close;
  $$(".nav-item").forEach(a => a.addEventListener("click", close));
  updateAgentUI();
}

function updateAgentUI() {
  const pill = $("#pill"); if (pill) pill.innerHTML = agentPill();
  const sa = $("#sideAgent");
  if (sa) {
    const on = online();
    sa.innerHTML = on.length
      ? on.slice(0, 2).map(a => `<div class="row small"><span class="dot on"></span><b>${esc(a.hostname)}</b><span class="muted" style="margin-left:auto">${a.wifi?.rssi != null ? a.wifi.rssi + " dBm" : "-"}</span></div>`).join("")
      : `<div class="small muted">ยังไม่มี notebook เชื่อมต่อ</div><a class="small b" href="/agent/ap-checker-agent.zip">${icon("download", "")} ดาวน์โหลด agent</a>`;
  }
  icons();
}

// agents are polled globally — the pill, sidebar and the live gauge all read S.agents
setInterval(async () => {
  try { S.agents = await api("/api/agents"); } catch { return; }
  updateAgentUI();
  if (route().page === "test" && route().slug) updateLive();
}, 1500);

// ---------------------------------------------------------------- home
async function renderHome() {
  S.slug = null; S.cfg = null; S.res = null;
  $("#app").innerHTML = `
  <div style="min-height:100vh;display:flex;flex-direction:column">
    <header class="top"><div class="logo">${icon("wifi")}</div><h1>AP Checker <span class="muted small" style="font-weight:500">· SCM Technologies</span></h1>
      <div class="right"><span id="homeAgents"></span></div></header>
    <main><div class="page">
      <div class="row" style="margin-bottom:18px"><div><h2 style="margin:0;font-size:22px">โปรเจกต์</h2>
        <div class="muted">เลือกงานที่จะทดสอบ หรือสร้างงานใหม่จากเกณฑ์ของงานเดิม</div></div>
        <button class="btn btn-primary" id="newBtn" style="margin-left:auto">${icon("plus")}โปรเจกต์ใหม่</button></div>
      <div class="grid g3" id="plist"><div class="muted">กำลังโหลด…</div></div>
      ${howItWorks()}
    </div></main>
  </div>`;
  $("#newBtn").onclick = newProjectModal;
  every(3000, async () => {
    S.agents = await api("/api/agents").catch(() => S.agents);
    const on = online();
    $("#homeAgents").innerHTML = `<span class="badge badge-outline"><span class="dot ${on.length ? "on" : "off"}"></span>${on.length ? `notebook ${on.length} เครื่องออนไลน์` : "ไม่มี notebook ออนไลน์"}</span>`;
  });
  S.projects = await api("/api/projects");
  $("#plist").innerHTML = S.projects.map(p => {
    if (p.errors.length) return `<div class="card pcard" onclick="location.hash='#/p/${esc(p.slug)}/settings'"><div class="card-c">
      <div class="b">${esc(p.name)}</div><div class="alert err" style="margin-top:10px">${icon("alert-triangle")}<div>ตั้งค่าผิด: ${esc(p.errors.join(" · "))}</div></div></div></div>`;
    const s = p.summary || {}, decided = (s.PASS || 0) + (s.FAIL || 0) + (s.RECORD || 0);
    return `<div class="card pcard" onclick="location.hash='#/p/${esc(p.slug)}/overview'">
      <div class="card-c" style="flex:1">
        <div class="row"><span class="badge badge-outline">${esc(p.customer || "—")}</span>
          ${s.FAIL ? `<span class="badge FAIL" style="margin-left:auto">ไม่ผ่าน ${s.FAIL}</span>` : ""}</div>
        <div class="b" style="font-size:16px;margin:10px 0 2px">${esc(p.name)}</div>
        <div class="small muted">${icon("calendar", "")} ${esc(p.window?.start)} → ${esc(p.window?.end)}</div>
        <div style="margin:16px 0 6px">${statusBar(s, p.total)}</div>
        <div class="small muted">ตัดสินแล้ว ${decided}/${p.total} · ผ่าน ${s.PASS || 0} · กำลังวัด ${s.RUNNING || 0}</div>
      </div>
      <div class="row small muted" style="border-top:1px solid var(--border);padding:10px 18px">
        ${icon("map-pin")} ${p.sites} จุด · ${icon("list-checks")} ${p.criteria} เกณฑ์ · ${p.measurements} ค่าวัด
        <span style="margin-left:auto" class="row"><span class="dot ${p.monitor_on ? "on" : "off"}"></span>monitor</span></div>
    </div>`;
  }).join("") + `<div class="card newcard" id="newCard"><div class="row">${icon("plus")} สร้างโปรเจกต์ใหม่</div></div>`;
  $("#newCard").onclick = newProjectModal;
  icons();
}

// How the numbers are produced — for the customer. Every line mirrors agent/poc_agent.py,
// app/evaluate.py and app/poller.py; change those → change this.
function howItWorks() {
  const box = (x, y, w, h, title, lines, strong) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="10" fill="${strong ? "#1f2a4d" : "#fff"}" stroke="${strong ? "#1f2a4d" : "#d4d4d8"}"/>
    <text x="${x + 14}" y="${y + 24}" font-size="14" font-weight="700" fill="${strong ? "#fff" : "#09090b"}">${title}</text>
    ${lines.map((l, i) => `<text x="${x + 14}" y="${y + 46 + i * 20}" font-size="12" fill="${strong ? "#d4d8e8" : "#52525b"}">${l}</text>`).join("")}`;
  const svg = `<svg viewBox="0 30 1000 290" class="arch" role="img" aria-label="สถาปัตยกรรม AP Checker" font-family="Inter, 'IBM Plex Sans Thai', system-ui, sans-serif">
    <defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z" fill="#71717a"/></marker>
      <marker id="ao" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z" fill="#f15a28"/></marker></defs>
    <line x1="274" y1="145" x2="404" y2="145" stroke="#f15a28" stroke-width="2.5" stroke-dasharray="7 5" marker-start="url(#ao)" marker-end="url(#ao)"/>
    <text x="339" y="132" font-size="12" font-weight="700" fill="#f15a28" text-anchor="middle">Wi-Fi</text>
    <text x="339" y="166" font-size="11" fill="#f15a28" text-anchor="middle">ช่วงที่ถูกวัดจริง</text>
    <line x1="582" y1="145" x2="736" y2="145" stroke="#71717a" stroke-width="2" marker-start="url(#ah)" marker-end="url(#ah)"/>
    <text x="659" y="132" font-size="12" fill="#52525b" text-anchor="middle">สาย LAN / switch</text>
    <polyline points="659,145 659,281 734,281" fill="none" stroke="#71717a" stroke-width="1.5" marker-end="url(#ah)"/>
    <text x="668" y="268" font-size="11" fill="#52525b">④</text>
    <line x1="494" y1="197" x2="494" y2="246" stroke="#f15a28" stroke-width="1.5" stroke-dasharray="4 4" marker-end="url(#ao)"/>
    <text x="502" y="226" font-size="11" fill="#f15a28">⑤ ping ผ่าน Wi-Fi</text>
    ${box(20, 40, 254, 250, "Notebook (เดินถือวัด)", ["Wi-Fi อย่างเดียว · ถอดสาย LAN", "① Web + คำนวณผลตามเกณฑ์", "② agent อ่าน RSSI · noise · ช่อง", "③ iperf3 client (ฝั่งรับข้อมูล)", "④ Monitor AP ทุก 60 วิ", "⑤ Walk test ping ทุก 0.2 วิ", "⑥ ค่าดิบ + เวลา → Excel / PDF", "ทั้งหมดอยู่ในเครื่องนี้เครื่องเดียว"], true)}
    ${box(408, 95, 172, 100, "AP ที่ทดสอบ", ["ก่อน = AP เดิม", "หลัง = AP ใหม่ (POC)"])}
    ${box(738, 85, 242, 120, "iperf3 server", ["เครื่องที่ต่อสาย LAN", "รัน iperf3 -s", "③ ปลายทางของ Speed test"])}
    ${box(408, 248, 172, 62, "อุปกรณ์ walk test", ["มือถือ / scanner · IP คงที่"])}
    ${box(738, 248, 242, 62, "WLC C9800 / AP", ["④ อ่านอย่างเดียว (show / ping)"])}
  </svg>`;

  const rows = [
    ["สัญญาณ RSSI (dBm)", "driver ของระบบปฏิบัติการ — Windows <code>netsh wlan show interfaces</code> · macOS <code>system_profiler</code> (แหล่งเดียวกับไอคอน Wi-Fi)",
      "อ่าน 3 ครั้ง ห่างกัน 1 วิ → ใช้<b>ค่ามัธยฐาน</b> · ตัดค่าเสีย (0 dBm) ทิ้งแล้วอ่านใหม่ · Windows รุ่นที่ไม่ให้ dBm: <code>dBm = Signal% ÷ 2 − 100</code> ตามนิยามของ Microsoft (0% = −100, 100% = −50 dBm) และติด <b>*</b> ว่าเป็นค่าประมาณ"],
    ["SNR (dB)", "RSSI และ noise floor จาก driver (macOS) · Windows ไม่ให้ noise → ใช้ค่าจาก survey tool (Ekahau / Hamina)", "<code>SNR = RSSI − Noise</code>"],
    ["Throughput (Mbps)", "<b>iperf3</b> — เครื่องมือวัดความเร็วเครือข่ายมาตรฐาน (ESnet) · ปลายทางเป็นเครื่องที่ต่อสาย LAN", "ส่งข้อมูล เครื่อง LAN → AP → notebook (downlink) 4 stream × 10 วิ · ทำ 3 รอบ → <b>ค่ามัธยฐาน</b> · ใช้ความเร็วที่<b>ฝั่งรับได้จริง</b>"],
    ["ลดทอนผ่านผนัง (dB)", "วัด RSSI 2 ฝั่งผนัง ชื่อคู่เดียวกัน", "<code>มัธยฐานฝั่ง AP − มัธยฐานอีกฝั่ง</code>"],
    ["รัศมีครอบคลุม (m)", "จุดวัดที่ใส่ระยะจาก AP", "ระยะไกลสุดที่ RSSI ยัง ≥ เกณฑ์"],
    ["Roaming / ไม่หลุด", "notebook ping อุปกรณ์ทุก 0.2 วิ ระหว่างเดินผ่าน AP", "ช่วงที่ไม่มีคำตอบติดกัน × 0.2 วิ = เวลาขาด · ขาด ≥ 1 วิ (ตั้งได้) นับเป็นหลุด 1 ครั้ง"],
    ["ความเสถียร AP", "Cisco C9800: <code>show ap uptime</code> ผ่าน SSH อ่านอย่างเดียว · AP ยี่ห้ออื่น: ping 3 ครั้ง", "uptime ลดลง = reboot · join uptime ลดลง = หลุดจาก controller · ping ไม่ตอบทั้ง 3 = down · ผ่านเมื่อจบช่วงวัดโดยไม่มีเหตุการณ์"],
    ["จำนวน client / retry", "<code>show wireless client summary</code> หรือกรอกจาก controller", "client สูงสุด ≥ เกณฑ์ และ retry % สูงสุด ≤ เกณฑ์"],
    ["ก่อน vs หลัง", "notebook เครื่องเดิม จุดเดิม วัดทั้ง 2 ช่วง", "ค่าหลัง ≥ ค่าก่อน − ค่าเผื่อที่ตกลง → ไม่แย่ลง"],
  ];
  const trust = [
    ["badge-check", "ใช้เครื่องมือมาตรฐาน", "ไม่ได้เขียนตัววัดเอง — อ่านจาก driver ของ OS, วัดความเร็วด้วย iperf3, ping (ICMP) และคำสั่ง show ของ Cisco · ระบบทำหน้าที่สั่งงาน รวบรวม และตัดสินผล"],
    ["shield-alert", "กันตัวเลขหลอก", "ไม่ยอมวัดความเร็วถ้าปลายทางเป็น notebook เครื่องเดียวกัน (ข้อมูลจะไม่ผ่าน AP) · ปลายทางต่อสาย LAN คอขวดจึงอยู่ที่ Wi-Fi · ตัดค่าที่อ่านผิดพลาด"],
    ["scale", "ตัดสินด้วยกฎตายตัว", "เกณฑ์เป็นตัวเลขที่ตกลงกับลูกค้าก่อนวัด · PASS / FAIL คำนวณอัตโนมัติจากค่าดิบ · ค่าที่กรอกเองติดป้ายแหล่งที่มาแยกจากค่าที่ notebook วัดได้"],
    ["file-search", "ตรวจสอบย้อนกลับได้", "ทุกค่าเก็บพร้อมเวลา จุด SSID ช่อง band · Export Excel ให้ตรวจเอง หรือเทียบกับ Ekahau / Hamina · logic การตัดสินมีชุดทดสอบอัตโนมัติ"],
  ];
  return `<div class="card how" style="margin-top:28px">
    <div class="card-h"><div><h3 class="card-t">หลักการทำงาน · วัดอย่างไร ทำไมเชื่อถือได้</h3>
      <p class="card-d">เดินถือ notebook เครื่องเดียวที่ต่อ Wi-Fi เหมือนผู้ใช้จริง — ระบบและตัววัดอยู่ในเครื่องนี้ ส่วน Speed test ยิงผ่าน AP ไปหาเครื่องที่ต่อสาย LAN</p></div></div>
    <div class="card-c stack">
      <div class="scroll"><div style="min-width:720px">${svg}</div></div>
      <ol class="steps">
        <li><div><b>เปิด</b> — ดับเบิลคลิก <code>start_ap_checker</code> บน notebook → ระบบ + ตัววัด Wi-Fi เปิดพร้อมกัน ค่าสัญญาณสดขึ้นหน้าเว็บทุกวินาที</div></li>
        <li><div><b>สั่งวัด</b> — เดินไปที่จุด กด "เริ่มทดสอบ" → agent อ่านค่าจาก driver Wi-Fi แล้วบันทึกพร้อม SSID ช่อง และ band ที่ต่ออยู่</div></li>
        <li><div><b>วัดความเร็ว</b> — iperf3 ส่งข้อมูลจากเครื่องที่ต่อสาย LAN ผ่าน AP มาที่ notebook = ความเร็วที่ผู้ใช้ได้จริง</div></li>
        <li><div><b>เฝ้าระวัง</b> — อ่านสถานะ AP ทุก 60 วิ ขณะระบบเปิดอยู่ และ ping อุปกรณ์ระหว่างเดิน โดย<b>ไม่แก้ config</b> อุปกรณ์</div></li>
        <li><div><b>ตัดสิน</b> — เก็บค่าดิบทุกค่า → คำนวณ PASS / FAIL ตามเกณฑ์ → รายงาน Excel / PDF</div></li>
      </ol>
      <div class="scroll"><table class="t"><tr><th>ค่าที่วัด</th><th>วัดจาก</th><th>วิธีคำนวณ</th></tr>
        ${rows.map(([a, b, c]) => `<tr><td class="b" style="white-space:nowrap">${a}</td><td>${b}</td><td>${c}</td></tr>`).join("")}</table></div>
      <div class="grid g4">${trust.map(([ic, t, d]) => `<div class="tile" style="cursor:default"><div class="ic">${icon(ic)}</div><div class="t">${t}</div><div class="d">${d}</div></div>`).join("")}</div>
      ${references()}
      <div class="small muted">${icon("info")} ใช้ notebook Windows หรือ macOS ที่มี Wi-Fi รุ่นไหนก็ได้ (iPad / Android ยังไม่รองรับ) · throughput ที่ได้คือความเร็วที่ notebook เครื่องนั้นได้จริง จึงควรใช้เครื่องเดิมวัดทั้งก่อนและหลัง</div>
    </div></div>`;
}

// Industry references for the method — each link was opened and its claim checked on 12 Oct 2026.
// Keep the wording to what the page actually says; re-check before quoting a new claim.
function references() {
  const a = (url, label) => `<a href="${url}" target="_blank" rel="noopener" style="color:#f15a28;text-decoration:underline">${label} ↗</a>`;
  const refs = [
    ["Speed test: iperf3 server ต่อสาย LAN, notebook วัดผ่าน Wi-Fi ของตัวเอง", "Ekahau Pro วัด throughput แบบเดียวกัน: ใช้ Wi-Fi ของ laptop ที่ต่อเครือข่ายอยู่ ยิงไปหา iPerf v3 server ในเครือข่าย",
      a("https://support.ekahau.com/hc/en-us/articles/41571239878417-Configuring-Active-Surveys", "Ekahau · Configuring Active Surveys")],
    ["Walk test / ความต่อเนื่อง: ping ระหว่างเดิน", "Ekahau Pro ทำ Active Ping Survey ด้วย Wi-Fi adapter ที่ต่ออยู่ ping ไปหา gateway หรือ host ที่กำหนด",
      a("https://support.ekahau.com/hc/en-us/articles/41571239878417-Configuring-Active-Surveys", "Ekahau · Active Ping Surveys")],
    ["เกณฑ์ RSSI ตัดสิน ผ่าน / ไม่ผ่าน", "Hamina แนะนำให้ออกแบบตามเกณฑ์ที่กำหนด เช่น coverage −65 dBm ขึ้นไป และกำหนด threshold ผ่าน/ไม่ผ่านเองได้",
      a("https://docs.hamina.com/hamina/basics/heatmaps", "Hamina · Heatmaps")],
    ["ติด AP ทดสอบจริง แล้ววัดรอบ ๆ (POC ก่อน / หลัง)", "Hamina เรียกวิธีนี้ว่า AP-on-a-Stick: วัดจากการติดตั้ง AP จริงแทนการจำลอง",
      a("https://docs.hamina.com/hamina/onsite/apos", "Hamina · AP-on-a-Stick Surveys")],
    ["เกจสัญญาณสดหน้างาน", "Hamina Onsite มี Realtime View แสดง AP รอบตัว พร้อมความแรงสัญญาณและช่อง แบบสด",
      a("https://docs.hamina.com/hamina/onsite/realtime-view", "Hamina · Realtime View")],
    ["เครื่องมือวัดความเร็ว", "iperf3 คือเครื่องมือวัด bandwidth สูงสุดของเครือข่าย IP โดย ESnet (open source)",
      a("https://software.es.net/iperf/", "ESnet · iperf3")],
  ];
  return `<div class="stack" style="gap:8px">
    <h4 style="margin:6px 0 0">อ้างอิงหลักการจากเครื่องมือมาตรฐานอุตสาหกรรม</h4>
    <div class="scroll"><table class="t"><tr><th>วิธีที่ระบบนี้ใช้</th><th>เครื่องมือมาตรฐานทำแบบเดียวกัน</th><th>แหล่งอ้างอิง</th></tr>
      ${refs.map(([m, s, l]) => `<tr><td class="b">${m}</td><td>${s}</td><td style="white-space:nowrap">${l}</td></tr>`).join("")}</table></div>
    <div class="small muted">${icon("info")} Ekahau / Hamina อ่านสัญญาณด้วยฮาร์ดแวร์เฉพาะ (Sidekick / Nomad) ซึ่งแม่นกว่า driver ของ notebook ถ้ามีไฟล์ survey จากเครื่องมือเหล่านี้ ให้ใช้ค่านั้นเป็นค่าหลักผ่านหน้า "กรอกเอง"</div>
  </div>`;
}

function newProjectModal() {
  const ok = S.projects.filter(p => !p.errors.length);
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="card modal"><div class="card-h"><h3 class="card-t">โปรเจกต์ใหม่</h3></div>
    <form class="card-c stack" id="npf">
      <div><label class="label">ชื่อโปรเจกต์</label><input class="input" name="name" required placeholder="เช่น CGH · POC Wi-Fi 7"></div>
      <div><label class="label">ลูกค้า</label><input class="input" name="customer" placeholder="ชื่อลูกค้า"></div>
      <div><label class="label">ใช้เกณฑ์ตั้งต้นจาก</label><select class="select" name="source">${ok.map(p => `<option value="${esc(p.slug)}">${esc(p.name)}</option>`).join("")}</select>
        <div class="small muted" style="margin-top:6px">copy จุดทดสอบและเกณฑ์มาให้แก้ต่อ · monitor AP จะเริ่มจากปิด</div></div>
      <div class="row" style="justify-content:flex-end"><button type="button" class="btn btn-outline" id="npc">ยกเลิก</button><button class="btn btn-primary">สร้าง</button></div>
    </form></div>`;
  document.body.appendChild(bg);
  const close = () => bg.remove();
  bg.addEventListener("click", e => { if (e.target === bg) close(); });
  $("#npc", bg).onclick = close;
  $("[name=name]", bg).focus();
  $("#npf", bg).onsubmit = async e => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try { const r = await api("/api/projects", { method: "POST", body: JSON.stringify(f) }); close();
      toast("สร้างโปรเจกต์แล้ว — ตั้งค่าจุดทดสอบและเกณฑ์ต่อได้เลย"); location.hash = `#/p/${r.slug}/settings`; }
    catch (err) { toast(err.message, true); }
  };
}

// ---------------------------------------------------------------- overview
async function loadCore() {
  const [res, ms] = await Promise.all([papi("/results"), papi("/measurements")]);
  S.res = res; S.ms = ms;
}

async function pageOverview(el) {
  await loadCore();
  const res = S.res, total = res.ap.length + res.ise.length, s = res.summary;
  const decided = (s.PASS || 0) + (s.FAIL || 0) + (s.RECORD || 0);
  const kpi = (st, ic) => `<div class="card kpi"><div class="card-c"><div class="l">${icon(ic)}${ST[st]}</div><div class="v" style="color:${st === "PENDING" ? "var(--fg)" : ST_COLOR[st]}">${s[st] || 0}</div></div></div>`;
  const mon = await papi("/monitor");
  el.innerHTML = `
  <div class="stack">
    <div class="card"><div class="card-c">
      <div class="row"><div><div class="b" style="font-size:18px">ความคืบหน้า ${Math.round(100 * decided / Math.max(total, 1))}%</div>
        <div class="muted small">ตัดสินแล้ว ${decided} จาก ${total} รายการ (เกณฑ์ × จุด${res.ise.length ? " + ISE" : ""})</div></div>
        <a class="btn btn-brand" style="margin-left:auto" href="#/p/${esc(S.slug)}/test">${icon("play")}เริ่มทดสอบ</a></div>
      <div style="margin-top:14px">${statusBar(s, total)}</div>
    </div></div>
    <div class="grid g4">${kpi("PASS", "check-circle-2")}${kpi("FAIL", "x-circle")}${kpi("RUNNING", "loader")}${kpi("PENDING", "circle-dashed")}</div>
    <div class="grid g2">
      <div class="card"><div class="card-h">${icon("list-todo")}<h3 class="card-t">ต้องทำต่อ</h3></div><div class="card-c" id="todo">${todoList(mon)}</div></div>
      <div class="card"><div class="card-h">${icon("history")}<h3 class="card-t">วัดล่าสุด</h3></div><div class="card-c">${recent()}</div></div>
    </div>
    <div class="grid g3">${S.cfg.sites.map(siteCard).join("")}</div>
  </div>`;
}

function todoList(mon) {
  const items = [], link = (q, txt, ic) => items.push(`<div class="todo">${icon(ic)}<div style="flex:1">${txt}</div><a class="btn btn-outline btn-sm" href="#/p/${esc(S.slug)}/${q}">ไป</a></div>`);
  if (!online().length) link("test", "เปิดnotebook (agent) บน notebook ที่ใช้วัด Wi-Fi", "laptop");
  if (crits("stability").length && !mon.enabled) link("settings?tab=monitor", "ตั้ง monitor AP — เกณฑ์ความเสถียรต้องใช้", "router");
  const has = (site, phase, kind) => S.ms.some(m => m.site === site && m.phase === phase && m.kind === kind);
  for (const st of S.cfg.sites) {
    const needGrid = [...crits("rssi_min"), ...crits("snr_min")].some(c => c.sites.includes(st.id));
    if (crits("compare").some(c => c.sites.includes(st.id)) && !has(st.id, "baseline", "grid"))
      link(`test?site=${st.id}&phase=baseline&test=grid`, `วัด <b>ก่อนเปลี่ยน AP</b> (baseline) ที่ ${esc(st.name)}`, "history");
    if (needGrid && !has(st.id, "poc", "grid")) link(`test?site=${st.id}&phase=poc&test=grid`, `วัดสัญญาณ (grid) ที่ ${esc(st.name)}`, "signal");
    for (const c of crits("tput_min")) if (c.sites.includes(st.id) && !has(st.id, "poc", c.kind))
      link(`test?site=${st.id}&phase=poc&test=iperf&kind=${encodeURIComponent(c.kind)}`, `Speed test "${esc(c.title)}" ที่ ${esc(st.name)}`, "gauge");
  }
  return items.slice(0, 7).join("") || `<div class="empty" style="padding:16px"><div class="ic">${icon("party-popper")}</div>ไม่มีงานค้าง — ดูผลที่หน้า "ผลตามเกณฑ์"</div>`;
}

function recent() {
  const rows = S.ms.slice(-8).reverse();
  if (!rows.length) return `<div class="muted small">ยังไม่มีค่าวัด</div>`;
  return `<table class="t">${rows.map(m => `<tr><td class="small muted" style="white-space:nowrap">${fmtTs(m.ts)}</td>
    <td>${esc(siteName(m.site))}</td><td>${esc(m.label || m.kind)}</td>
    <td style="text-align:right;white-space:nowrap">${m.tput_mbps != null ? `<b>${m.tput_mbps}</b> Mbps` : m.rssi != null ? `<b>${m.rssi}</b> dBm` : m.ok != null ? (m.ok ? "✓" : "✗") : ""}</td></tr>`).join("")}</table>`;
}

function siteCard(st) {
  const rs = S.res.ap.filter(r => r.site === st.id);
  return `<div class="card"><div class="card-c">
    <div class="row"><span class="badge badge-outline">จุด ${st.id}</span><span class="small muted" style="margin-left:auto">${esc(st.ap_model || "")} · ${esc(st.height || "")}</span></div>
    <div class="b" style="margin:8px 0 10px">${esc(st.name)}</div>
    <div class="chips">${rs.map(r => { const c = S.cfg.criteria.find(x => x.no === r.no);
      return `<span class="badge ${r.status}" title="${esc(c?.title)} · ${esc(r.value)}">#${esc(r.no)}</span>`; }).join("")}</div>
    <div class="row" style="margin-top:12px"><a class="btn btn-outline btn-sm" href="#/p/${esc(S.slug)}/test?site=${st.id}">${icon("play")}ทดสอบจุดนี้</a></div>
  </div></div>`;
}

// ---------------------------------------------------------------- test (the main working screen)
function testDefaults(q) {
  const tput = crits("tput_min");
  const t = S.t || { site: S.cfg.sites[0].id, phase: "poc", test: "grid", tab: "auto", agent: null, distance: "", repeat: 3,
    kind: tput[0]?.kind || "", side: "near", wallLabel: "W1", walkIp: "", walkDur: 120, label: "" };
  if (q.site) t.site = +q.site;
  if (q.phase) t.phase = q.phase;
  if (q.test) { t.test = q.test; t.tab = "auto"; }   // a "ไป" link names an automatic test — leave ISE / manual
  if (q.kind) t.kind = q.kind;
  S.t = t;
  return t;
}

function testTypes() {
  const out = [];
  if ([...crits("rssi_min"), ...crits("snr_min"), ...crits("radius")].length) out.push(["grid", "สัญญาณ", "signal", "RSSI / SNR ที่จุดยืน"]);
  if (crits("tput_min").length) out.push(["iperf", "Speed test", "gauge", "iperf3 ดาวน์โหลด"]);
  if (crits("wall_loss").length) out.push(["wall", "ผ่านผนัง", "brick-wall", "คู่ near / far"]);
  if (crits("walk").length) out.push(["walk", "Walk test", "footprints", "เดินแล้วดูว่าหลุดไหม"]);
  return out;
}

const nextLabel = t => {
  const n = S.ms.filter(m => m.site === t.site && m.phase === t.phase && m.kind === "grid").length + 1;
  return `G${String(n).padStart(2, "0")}`;
};

async function pageTest(el, q) {
  S.ms = await papi("/measurements");
  const t = testDefaults(q);
  if (!testTypes().some(x => x[0] === t.test)) t.test = testTypes()[0]?.[0] || "grid";
  const ise = S.cfg.ise_usecases || [];
  el.innerHTML = `
  <div class="grid g-test">
    <div class="stack">
      <div class="card"><div class="card-h">${icon("laptop")}<h3 class="card-t">Notebook</h3><span class="small muted" style="margin-left:auto" id="agentMeta"></span></div>
        <div class="card-c" id="live"></div></div>
      <div class="card"><div class="card-h">${icon("activity")}<h3 class="card-t">ผลการทดสอบ</h3></div><div class="card-c" id="jobs"></div></div>
    </div>
    <div class="card" id="testCard">
      <div class="tablist">
        <button class="tab ${t.tab === "auto" ? "on" : ""}" data-tab="auto">ทดสอบอัตโนมัติ</button>
        <button class="tab ${t.tab === "manual" ? "on" : ""}" data-tab="manual">กรอกเอง</button>
        ${ise.length ? `<button class="tab ${t.tab === "ise" ? "on" : ""}" data-tab="ise">ISE</button>` : ""}
      </div>
      <div class="card-c" id="testBody"></div>
    </div>
  </div>`;
  $$("#testCard .tab").forEach(b => b.onclick = () => { t.tab = b.dataset.tab; $$("#testCard .tab").forEach(x => x.classList.toggle("on", x === b)); drawTestBody(); });
  drawTestBody();
  updateLive();
  every(1500, refreshJobs);
}

function drawTestBody() {
  const t = S.t, body = $("#testBody");
  if (t.tab === "manual") return drawManual(body);
  if (t.tab === "ise") return drawIse(body);
  const seg = (key, opts) => `<div class="seg" data-seg="${key}">${opts.map(([v, l]) => `<button type="button" data-v="${v}" class="${String(t[key]) === String(v) ? "on" : ""}">${esc(l)}</button>`).join("")}</div>`;
  const tput = crits("tput_min");
  if (!t.label || t.test === "grid") t.label = t.label && !/^G\d+$/.test(t.label) ? t.label : nextLabel(t);
  let fields = "";
  if (t.test === "grid") fields = `
    <div class="field"><label class="label">ชื่อจุด</label><input class="input" data-k="label" value="${esc(t.label)}"></div>
    <div class="field"><label class="label">ระยะจาก AP (m) <span class="muted">ไม่บังคับ</span></label><input class="input" type="number" step="0.1" min="0" data-k="distance" value="${esc(t.distance)}"></div>`;
  if (t.test === "iperf") fields = `
    <div class="field" style="grid-column:1/-1"><label class="label">วัดตามเกณฑ์</label><select class="select" data-k="kind">${tput.map(c => `<option value="${esc(c.kind)}" ${c.kind === t.kind ? "selected" : ""}>#${esc(c.no)} ${esc(c.title)} (${esc(c.target)})</option>`).join("")}</select></div>
    <div class="field"><label class="label">จำนวนรอบ</label><input class="input" type="number" min="1" max="10" data-k="repeat" value="${t.repeat}"></div>
    <div class="field"><label class="label">ระยะจาก AP (m)</label><input class="input" type="number" step="0.1" min="0" data-k="distance" value="${esc(t.distance)}"></div>`;
  if (t.test === "wall") fields = `
    <div class="field"><label class="label">ชื่อคู่</label><input class="input" data-k="wallLabel" value="${esc(t.wallLabel)}"></div>
    <div class="field"><label class="label">ฝั่ง</label>${seg("side", [["near", "ฝั่ง AP"], ["far", "หลังผนัง"]])}</div>`;
  if (t.test === "walk") fields = `
    <div class="field"><label class="label">IP ของอุปกรณ์ที่ถือเดิน</label><input class="input" data-k="walkIp" value="${esc(t.walkIp)}" placeholder="192.168.1.50"></div>
    <div class="field"><label class="label">เวลาเดิน (วินาที)</label><input class="input" type="number" min="10" max="900" data-k="walkDur" value="${t.walkDur}"></div>`;
  const hint = { grid: "ยืนที่จุดวัด ถือ notebook สูงประมาณ 1.2 m แล้วกดเริ่ม — วัด 3 ครั้งเอาค่ากลาง",
    iperf: S.cfg.iperf_server ? `ยิงไปที่ iperf3 server ${esc(S.cfg.iperf_server)} ผ่าน AP · notebook Wi-Fi รุ่นไหนก็ได้ · ใช้เวลาประมาณ 15 วินาทีต่อรอบ`
      : "ยังไม่ได้ตั้ง iperf3 server — ถ้าใช้ notebook เครื่องเดียว: เปิด APCheck.exe บน PC ที่ต่อสาย LAN แล้วกด เครื่องปลายทาง (agent หาเจอเอง ไม่ต้องลง iperf3) หรือใส่ IP เครื่องที่รัน iperf3 -s ใน ตั้งค่าโปรเจกต์ → ทั่วไป",
    wall: "วัดฝั่ง AP ก่อน แล้วไปอีกฝั่งของผนังที่ระยะเท่ากัน ใช้ชื่อคู่เดียวกัน",
    walk: "ระบบ ping อุปกรณ์ทุก 0.2 วินาที · ตั้ง IP คงที่ให้อุปกรณ์ก่อน · ขาดต่อเนื่องเกินเกณฑ์ = หลุด" }[t.test];
  const needsAgent = t.test !== "walk";
  body.innerHTML = `
    <div class="stack">
      <div><label class="label">จุดทดสอบ</label>${seg("site", S.cfg.sites.map(s => [s.id, s.name]))}</div>
      <div><label class="label">ช่วง</label>${seg("phase", (S.cfg.phases || [{ id: "baseline", name: "ก่อน" }, { id: "poc", name: "หลัง" }]).map(p => [p.id, p.name]))}</div>
      <div><label class="label">การทดสอบ</label><div class="tiles">${testTypes().map(([id, n, ic, d]) => `
        <button type="button" class="tile ${t.test === id ? "on" : ""}" data-test="${id}"><span class="ic">${icon(ic)}</span><span class="t">${n}</span><span class="d">${d}</span></button>`).join("")}</div></div>
      <div class="fields">${fields}</div>
      <div class="alert ${t.test === "iperf" && !S.cfg.iperf_server ? "warn" : "info"}">${icon("info")}<div>${hint}</div></div>
      <div class="row"><button class="btn btn-brand btn-lg" id="go" ${needsAgent && !online().length ? "disabled" : ""}>${icon("play")}เริ่มทดสอบ</button>
        <span class="small muted" id="goHint">${needsAgent && !online().length ? "ต้องเปิด agent บน notebook ก่อน (ดูด้านซ้าย)" : ""}</span></div>
    </div>`;
  $$("[data-seg]", body).forEach(g => $$("button", g).forEach(b => b.onclick = () => {
    const key = g.dataset.seg; t[key] = key === "site" ? +b.dataset.v : b.dataset.v;
    if (key !== "side") t.label = "";
    drawTestBody();
  }));
  $$("[data-test]", body).forEach(b => b.onclick = () => { t.test = b.dataset.test; drawTestBody(); });
  $$("[data-k]", body).forEach(i => i.oninput = () => { t[i.dataset.k] = i.type === "number" && i.value !== "" ? +i.value : i.value; });
  $("#go").onclick = startTest;
  icons();
}

async function startTest() {
  const t = S.t, btn = $("#go");
  if (t.test === "walk") {
    if (!t.walkIp) return toast("ใส่ IP ของอุปกรณ์ก่อน", true);
    btn.disabled = true; btn.innerHTML = `${icon("loader-2", "spin")}กำลังเดินทดสอบ ${t.walkDur} วินาที — เริ่มเดินได้เลย`; icons();
    try { const r = await post("/walk", { site: t.site, target: t.walkIp, duration_s: t.walkDur });
      toast(r.drops ? `หลุด ${r.drops} ครั้ง · ขาดนานสุด ${Math.round(r.max_gap_ms)} ms` : `ไม่หลุด ✓ · loss ${r.loss_pct}%`, !!r.drops); }
    catch (e) { toast(e.message, true); }
    S.ms = await papi("/measurements"); return drawTestBody();
  }
  const agent = t.agent && online().find(a => a.id === t.agent) ? t.agent : online()[0]?.id;
  if (!agent) return toast("ไม่มี notebook ออนไลน์", true);
  const body = { agent_id: agent, test: t.test, site: t.site, phase: t.phase };
  if (t.test === "grid") Object.assign(body, { label: t.label || nextLabel(t), distance_m: t.distance === "" ? null : +t.distance });
  if (t.test === "iperf") Object.assign(body, { kind: t.kind, repeat: +t.repeat || 3, label: t.kind, distance_m: t.distance === "" ? null : +t.distance });
  if (t.test === "wall") Object.assign(body, { label: t.wallLabel, side: t.side });
  try { await post("/jobs", body); toast("ส่งคำสั่งไปที่ notebook แล้ว"); refreshJobs(); }
  catch (e) { toast(e.message, true); }
}

function sparkline(vals, thr) {
  if (vals.length < 2) return "";
  const w = 300, h = 54, lo = -95, hi = -25, x = i => (i / (vals.length - 1)) * w, y = v => h - ((Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * h;
  return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" preserveAspectRatio="none" aria-label="RSSI ย้อนหลัง">
    <line x1="0" x2="${w}" y1="${y(thr)}" y2="${y(thr)}" stroke="#71717a" stroke-dasharray="4 4" stroke-width="1"/>
    <polyline fill="none" stroke="#1f2a4d" stroke-width="2" vector-effect="non-scaling-stroke" points="${vals.map((v, i) => `${x(i)},${y(v)}`).join(" ")}"/></svg>`;
}

function updateLive() {
  const el = $("#live"); if (!el || !S.t) return;
  const on = online(), t = S.t;
  if (!on.length) {
    el.innerHTML = `<div class="empty" style="padding:8px 4px 4px;text-align:left">
      <div class="row" style="margin-bottom:6px"><span class="dot off"></span><b style="color:var(--fg)">ยังไม่มี notebook เชื่อมต่อ</b></div>
      <ol class="steps" style="color:var(--fg-2)">
        <li><div>ถอดสาย LAN ของ notebook ต่อ Wi-Fi ของ AP ที่จะทดสอบ</div></li>
        <li><div>ในโฟลเดอร์ <code>ap-checker</code> ดับเบิลคลิก <code>start_ap_checker.command</code> — เปิดระบบ + ตัววัด Wi-Fi ให้เอง</div></li>
        <li><div>เปิดหน้าต่าง Terminal ที่ขึ้นมาทิ้งไว้ — notebook จะขึ้นที่นี่ภายใน 2–3 วินาที</div></li>
      </ol>
      <div class="small muted" style="margin-top:8px">ใช้ notebook อีกเครื่องเดินวัดแทน: <a class="b" href="/agent/ap-checker-agent.zip" style="color:var(--primary)">ดาวน์โหลด agent</a> → ดับเบิลคลิก <code>start_agent</code> → ใส่ IP วง LAN ของเครื่องนี้ (ไม่ใช่ localhost) · Mac ขึ้น "Not Opened" ครั้งแรก: กด Done → System Settings → Privacy &amp; Security → Open Anyway</div></div>`;
    $("#agentMeta").textContent = "";
  } else {
    if (!t.agent || !on.some(a => a.id === t.agent)) t.agent = on[0].id;
    const a = on.find(x => x.id === t.agent), w = a.wifi || {}, thr = rssiMin();
    const stale = a.rssi_age == null || a.rssi_age > 30;   // Wi-Fi dropped / no good read for 30 s (macOS reads can stall ~15 s)
    const r = stale ? null : w.rssi, snr = r != null && w.noise != null ? r - w.noise : null;
    const col = r == null ? "var(--mfg)" : r >= thr + 5 ? "var(--pass)" : r >= thr ? "#65a30d" : r >= thr - 10 ? "var(--run)" : "var(--fail)";
    const pos = v => `${Math.max(0, Math.min(100, ((v + 95) / 70) * 100))}%`;
    $("#agentMeta").innerHTML = on.length > 1
      ? `<select class="select sm" id="agentSel" style="width:auto">${on.map(x => `<option value="${esc(x.id)}" ${x.id === a.id ? "selected" : ""}>${esc(x.hostname)}</option>`).join("")}</select>`
      : `<span class="row"><span class="dot on"></span>${esc(a.hostname)} · ${esc(a.os || "")}</span>`;
    el.innerHTML = `
      <div class="row" style="align-items:flex-end;gap:16px">
        <div class="rssi-big" style="color:${col}">${r ?? "--"}<small>dBm</small></div>
        <div class="small muted" style="padding-bottom:6px">${a.busy ? `<span class="badge RUNNING">${icon("loader-2", "spin")}กำลังทดสอบ</span>` : stale ? "อ่านสัญญาณไม่ได้ — Wi-Fi หลุด?" : a.rssi_age > 5 ? `อ่านล่าสุด ${a.rssi_age} วิ.ที่แล้ว` : "RSSI สด"}${w.rssi_estimated ? " · ประมาณจาก %" : ""}</div>
      </div>
      <div class="meter" style="margin:16px 0 6px"><span class="thr" style="left:${pos(thr)}" title="เกณฑ์ ${thr} dBm"></span>${r != null ? `<span class="needle" style="left:${pos(r)}"></span>` : ""}</div>
      <div class="row small muted" style="justify-content:space-between"><span>-95</span><span>เกณฑ์ ${thr}</span><span>-25 dBm</span></div>
      <div class="chips" style="margin-top:14px">
        <span class="chip">SNR <b>${snr ?? "—"}</b>${snr != null ? " dB" : ""}</span>
        <span class="chip">Noise <b>${stale ? "—" : w.noise ?? "—"}</b></span>
        <span class="chip">ช่อง <b>${w.channel ?? "—"}</b> ${esc(w.band || "")}${w.width_mhz ? ` · ${w.width_mhz} MHz` : ""}</span>
        <span class="chip"><b>${esc(w.phy || "—")}</b></span>
        <span class="chip">SSID <b>${esc(w.ssid || "—")}</b></span>
        ${w.tx_rate_mbps ? `<span class="chip">Tx <b>${w.tx_rate_mbps}</b> Mbps</span>` : ""}
      </div>
      <div style="margin-top:12px">${sparkline(a.history || [], thr)}</div>
      `;
    const sel = $("#agentSel"); if (sel) sel.onchange = () => { t.agent = sel.value; updateLive(); };
  }
  const go = $("#go");
  if (go && S.t.test !== "walk" && go.disabled !== !on.length && !go.innerHTML.includes("spin")) {
    go.disabled = !on.length; $("#goHint").textContent = on.length ? "" : "ต้องเปิด agent บน notebook ก่อน (ดูด้านซ้าย)";
  }
  icons();
}

let lastJobState = "";
async function refreshJobs() {
  const el = $("#jobs"); if (!el) return;
  const jobs = await papi("/jobs").catch(() => []);
  const state = jobs.map(j => j.id + j.status).join();
  if (state === lastJobState && el.innerHTML) return;
  if (lastJobState && jobs.some(j => j.status === "done" || j.status === "error")) S.ms = await papi("/measurements");
  lastJobState = state;
  const name = { grid: "สัญญาณ", iperf: "Speed test", wall: "ผ่านผนัง" };
  const ic = { queued: icon("clock", ""), running: icon("loader-2", "spin"), done: `<span style="color:var(--pass)">${icon("check-circle-2")}</span>`, error: `<span style="color:var(--fail)">${icon("x-circle")}</span>` };
  el.innerHTML = jobs.length ? jobs.slice(0, 8).map(j => `<div class="todo">${ic[j.status]}
      <div style="flex:1;min-width:0"><div><b>${name[j.test] || j.test}</b> · ${esc(siteName(j.params.site))} · ${j.params.phase === "baseline" ? "ก่อน" : "หลัง"}</div>
      <div class="small ${j.status === "error" ? "" : "muted"}" style="${j.status === "error" ? "color:var(--fail)" : ""};overflow-wrap:anywhere">${esc(j.message || { queued: "รอ notebook รับงาน…", running: "กำลังวัด…" }[j.status] || "")}</div></div>
      <span class="small muted" style="white-space:nowrap">${ago(j.created)}</span></div>`).join("")
    : `<div class="muted small">ยังไม่มีการทดสอบในรอบนี้ — เลือกจุดและกด "เริ่มทดสอบ"</div>`;
  if (S.t?.test === "grid" && $("[data-k=label]") && /^G\d+$/.test(S.t.label)) { S.t.label = nextLabel(S.t); $("[data-k=label]").value = S.t.label; }
  icons();
}

function drawManual(body) {
  const t = S.t, opts = [];
  const add = (kind, cat, text) => { if (!opts.some(o => o.kind === kind)) opts.push({ kind, cat, text }); };
  if ([...crits("rssi_min"), ...crits("snr_min"), ...crits("radius")].length) add("grid", "grid", "จุดสัญญาณจาก survey tool (RSSI / SNR)");
  crits("wall_loss").forEach(() => add("wall", "wall", "ผนัง near / far"));
  crits("tput_min").forEach(c => add(c.kind, "tput", `Throughput · ${c.title}`));
  crits("clients_retry").forEach(() => { add("clients", "clients", "จำนวน client พร้อมกัน"); add("retry", "retry", "Retry rate %"); });
  crits("walk").forEach(() => add("walk", "walk", "รอบเดิน (ผลจากเครื่องมืออื่น)"));
  crits("device_compat").forEach(() => add("device", "device", "อุปกรณ์เชื่อมได้ / ไม่ได้"));
  crits("stability").forEach(() => add("event", "event", "เหตุการณ์ AP reboot / หลุด"));
  t.mkind = opts.some(o => o.kind === t.mkind) ? t.mkind : opts[0]?.kind;
  const cat = opts.find(o => o.kind === t.mkind)?.cat;
  const f = (cats, label, html) => cats.split(" ").includes(cat) ? `<div class="field"><label class="label">${label}</label>${html}</div>` : "";
  const inp = (n, type = "number", extra = "") => `<input class="input" name="${n}" type="${type}" ${type === "number" ? 'step="0.1"' : ""} ${extra}>`;
  body.innerHTML = `<form class="stack" id="mf">
    <div class="alert info">${icon("info")}<div>ใช้เมื่อค่ามาจาก survey tool (Hamina / Ekahau), controller หรือดูด้วยตา — ค่าที่วัดจาก agent ไม่ต้องกรอกซ้ำ</div></div>
    <div class="fields">
      <div class="field"><label class="label">จุดทดสอบ</label><select class="select" name="site">${S.cfg.sites.map(s => `<option value="${s.id}" ${s.id === t.site ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></div>
      <div class="field"><label class="label">ช่วง</label><select class="select" name="phase">${(S.cfg.phases || []).map(p => `<option value="${p.id}" ${p.id === t.phase ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></div>
      <div class="field" style="grid-column:span 2"><label class="label">ประเภท</label><select class="select" id="mkind">${opts.map(o => `<option value="${esc(o.kind)}" ${o.kind === t.mkind ? "selected" : ""}>${esc(o.text)}</option>`).join("")}</select></div>
      ${f("grid wall walk device event", "ชื่อจุด / รุ่นอุปกรณ์", inp("label", "text"))}
      ${f("grid wall tput", "RSSI (dBm)", inp("rssi", "number", 'max="0"'))}
      ${f("grid", "Noise (dBm)", inp("noise", "number", 'max="0"'))}
      ${f("grid", "SNR (dB)", inp("snr"))}
      ${f("grid tput", "ระยะจาก AP (m)", inp("distance_m", "number", 'min="0"'))}
      ${f("wall", "ฝั่ง", `<select class="select" name="side"><option value="near">ฝั่ง AP</option><option value="far">หลังผนัง</option></select>`)}
      ${f("tput", "Throughput (Mbps)", inp("tput_mbps", "number", 'min="0"'))}
      ${f("clients retry", cat === "retry" ? "Retry (%)" : "จำนวน client", inp("value", "number", 'min="0"'))}
      ${f("walk", "ช่วงขาดนานสุด (ms)", inp("value", "number", 'min="0"'))}
      ${f("walk", "หลุดกี่ครั้ง", inp("drops", "number", 'min="0" value="0"'))}
      ${f("device", "Band", inp("band", "text", 'placeholder="5 GHz"'))}
      ${f("device", "Security", inp("security", "text", 'placeholder="WPA2-Enterprise"'))}
      ${f("device", "เชื่อมได้?", `<select class="select" name="ok"><option value="true">ได้</option><option value="false">ไม่ได้</option></select>`)}
    </div>
    <div><label class="label">หมายเหตุ</label><input class="input" name="note"></div>
    <div><button class="btn btn-primary">${icon("save")}บันทึก</button></div></form>`;
  $("#mkind").onchange = e => { t.mkind = e.target.value; drawManual(body); };
  $("#mf").onsubmit = async e => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(e.target)), num = v => v === "" || v == null ? null : +v;
    const m = { site: +d.site, phase: d.phase, kind: t.mkind, label: d.label || null, note: d.note || null, extra: {} };
    ["rssi", "noise", "snr", "distance_m", "tput_mbps", "value"].forEach(k => { if (k in d) m[k] = num(d[k]); });
    if (cat === "wall") m.extra.side = d.side;
    if (cat === "walk") m.extra.drops = num(d.drops) || 0;
    if (cat === "device") { m.ok = d.ok === "true"; m.extra.band = d.band; m.extra.security = d.security; }
    try { const r = await post("/measurements", m); toast(`บันทึกแล้ว #${r.id}`); e.target.reset(); S.ms = await papi("/measurements"); }
    catch (err) { toast(err.message, true); }
  };
  icons();
}

function drawIse(body) {
  const uc = S.cfg.ise_usecases || [];
  body.innerHTML = `<form class="stack" id="isef">
    <div class="field"><label class="label">Use case</label><select class="select" name="uc" id="ucSel">${uc.map(u => `<option value="${u.no}">${u.no} · ${esc(u.title)}</option>`).join("")}</select></div>
    <div class="alert info" id="ucHint"></div>
    <div class="fields">
      <div class="field"><label class="label">กรณี</label><select class="select" name="case"><option value="positive">บวก — ต้องผ่าน</option><option value="negative">ลบ — ต้องถูกปฏิเสธ</option></select></div>
      <div class="field"><label class="label">ผลตรงตามเกณฑ์?</label><select class="select" name="ok"><option value="true">ตรง</option><option value="false">ไม่ตรง</option></select></div>
    </div>
    <div><label class="label">หลักฐาน (ISE Live Log / screenshot)</label><input class="input" name="note"></div>
    <div><button class="btn btn-primary">${icon("save")}บันทึก</button></div></form>`;
  const hint = () => { const u = uc.find(x => x.no === +$("#ucSel").value); $("#ucHint").innerHTML = `${icon("info")}<div><b>ทดสอบด้วย:</b> ${esc(u.with)}<br><b>บวก:</b> ${esc(u.positive)}<br><b>ลบ:</b> ${esc(u.negative)}</div>`; icons(); };
  $("#ucSel").onchange = hint; hint();
  $("#isef").onsubmit = async e => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(e.target));
    try { await post("/measurements", { site: S.cfg.sites[0].id, phase: "poc", kind: "ise", value: +d.uc, ok: d.ok === "true", note: d.note || null, extra: { case: d.case } });
      toast(`บันทึก ISE use case ${d.uc} แล้ว`); }
    catch (err) { toast(err.message, true); }
  };
}

// ---------------------------------------------------------------- criteria
function critTable(res) {
  return `<table class="t"><tr><th style="width:36px">#</th><th>เกณฑ์</th>${S.cfg.sites.map(s => `<th>${esc(s.name)}<div class="small" style="font-weight:500">${esc(s.ap_model || "")}</div></th>`).join("")}</tr>
    ${S.cfg.criteria.map(c => `<tr><td class="b">${esc(c.no)}</td><td><div class="small" style="color:var(--orange);font-weight:600">${esc(c.group || "")}</div>${esc(c.title)}<div class="small muted">${esc(c.target)}</div></td>
      ${S.cfg.sites.map(s => { const r = res.ap.find(x => x.no === c.no && x.site === s.id);
        return r ? `<td class="crit-cell">${badge(r.status)}<div class="v">${esc(r.value)}</div><div class="d">${esc(r.detail)}</div></td>` : `<td class="muted" style="text-align:center">—</td>`; }).join("")}</tr>`).join("")}</table>`;
}
function iseTable(res) {
  const uc = S.cfg.ise_usecases || [];
  return `<table class="t"><tr><th>#</th><th>Use case</th><th>ต้องผ่าน</th><th>ต้องถูกปฏิเสธ</th><th>ผล</th></tr>
    ${uc.map((u, i) => `<tr><td class="b">${u.no}</td><td>${esc(u.title)}<div class="small muted">${esc(u.with)}</div></td><td>${esc(u.positive)}</td><td>${esc(u.negative)}</td>
      <td class="crit-cell">${badge(res.ise[i].status)}<div class="v">${esc(res.ise[i].value)}</div><div class="d">${esc(res.ise[i].detail)}</div></td></tr>`).join("")}</table>`;
}
async function pageCriteria(el) {
  await loadCore();
  el.innerHTML = `<div class="stack">
    <div class="card"><div class="card-h"><h3 class="card-t">เกณฑ์ AP · ${S.cfg.criteria.length} ข้อ × ${S.cfg.sites.length} จุด</h3></div><div class="card-c scroll">${critTable(S.res)}</div></div>
    ${(S.cfg.ise_usecases || []).length ? `<div class="card"><div class="card-h"><h3 class="card-t">ISE · ${S.cfg.ise_usecases.length} use case</h3></div><div class="card-c scroll">${iseTable(S.res)}</div></div>` : ""}</div>`;
}

// ---------------------------------------------------------------- access points
async function pageAps(el) {
  const [mon, st, ev] = await Promise.all([papi("/monitor"), papi("/settings"), papi("/events")]);
  const m = S.cfg.monitor || { type: "none" };
  const names = [...new Set([...mon.latest.map(a => a.ap_name), ...Object.keys(st.ap_site), ...Object.keys(m.targets || {})])];
  const latestTs = mon.latest.reduce((x, a) => a.ts > x ? a.ts : x, "");
  const dur = s => s == null ? "—" : `${Math.floor(s / 86400)}d ${Math.floor(s % 86400 / 3600)}h ${Math.floor(s % 3600 / 60)}m`;
  const typeName = { c9800: "Cisco C9800 (SSH)", ping: "Ping (AP ทุกยี่ห้อ)", none: "ปิด" }[m.type] || m.type;
  el.innerHTML = `<div class="stack">
    <div class="card"><div class="card-c row" style="gap:16px">
      <div class="logo" style="width:40px;height:40px;border-radius:10px">${icon("router")}</div>
      <div><div class="b">Monitor: ${esc(typeName)}</div><div class="small muted">${mon.enabled ? `${esc(mon.target)} · poll ล่าสุด ${fmtTs(mon.last_ok)}` : "ยังไม่เปิด — ตั้งที่ ตั้งค่าโปรเจกต์ → Monitor AP"}</div>
        ${mon.last_error ? `<div class="small" style="color:var(--fail)">${esc(mon.last_error)}</div>` : ""}</div>
      <div class="row" style="margin-left:auto">
        ${mon.enabled ? `<button class="btn btn-outline btn-sm" id="pollNow">${icon("refresh-cw")}Poll ตอนนี้</button>` : ""}
        <a class="btn btn-outline btn-sm" href="#/p/${esc(S.slug)}/settings?tab=monitor">${icon("settings")}ตั้งค่า</a></div>
    </div></div>
    <div class="card"><div class="card-h"><h3 class="card-t">Access Points</h3><span class="small muted">กำหนดว่า AP แต่ละตัวอยู่จุดไหน — ใช้กับเกณฑ์ client และความเสถียร</span></div>
      <div class="card-c scroll">${names.length ? `<table class="t"><tr><th>สถานะ</th><th>AP</th><th>อยู่จุด</th><th>Uptime</th><th>Join uptime</th><th>Client</th><th>เห็นล่าสุด</th></tr>
        ${names.map(n => { const a = mon.latest.find(x => x.ap_name === n); const up = a && a.ts === (mon.last_ok || latestTs);   // seen in the last poll — with one AP down, the newest snapshot is stale
          return `<tr><td><span class="row"><span class="dot ${up ? "on" : mon.enabled ? "bad" : "off"}"></span>${up ? "ออนไลน์" : mon.enabled ? "ไม่เห็น" : "—"}</span></td>
          <td class="b">${esc(n)}${m.targets?.[n] ? `<div class="small muted">${esc(m.targets[n])}</div>` : ""}</td>
          <td><select class="select sm apsite" data-ap="${esc(n)}" style="min-width:150px"><option value="">— ยังไม่ระบุ —</option>${S.cfg.sites.map(s => `<option value="${s.id}" ${st.ap_site[n] === s.id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></td>
          <td>${dur(a?.uptime_s)}</td><td>${dur(a?.join_uptime_s)}</td><td>${a?.clients ?? "—"}</td><td class="small muted">${fmtTs(a?.ts)}</td></tr>`; }).join("")}</table>`
        : `<div class="empty"><div class="ic">${icon("router")}</div><h3>ยังไม่เห็น AP</h3>เปิด monitor ในหน้าตั้งค่า แล้ว AP จะขึ้นที่นี่เอง</div>`}</div></div>
    <div class="card"><div class="card-h"><h3 class="card-t">เหตุการณ์</h3></div><div class="card-c scroll">${ev.length ? `<table class="t"><tr><th>เวลา</th><th>AP</th><th>เหตุการณ์</th><th>รายละเอียด</th></tr>
      ${ev.slice().reverse().slice(0, 100).map(e => `<tr><td class="small" style="white-space:nowrap">${fmtTs(e.ts)}</td><td>${esc(e.ap_name || "—")}</td>
        <td><span class="badge ${["reboot", "disjoin", "down"].includes(e.type) ? "FAIL" : e.type === "poll_error" ? "RUNNING" : "PENDING"}">${esc(e.type)}</span></td><td class="small">${esc(e.detail)}</td></tr>`).join("")}</table>`
      : `<div class="muted small">ไม่มีเหตุการณ์</div>`}</div></div></div>`;
  $$(".apsite", el).forEach(s => s.onchange = async () => {
    const ap_site = { ...st.ap_site };
    if (s.value) ap_site[s.dataset.ap] = +s.value; else delete ap_site[s.dataset.ap];
    try { await papi("/settings", { method: "PUT", body: JSON.stringify({ ap_site }) }); st.ap_site = ap_site; toast("บันทึกแล้ว"); }
    catch (e) { toast(e.message, true); }
  });
  const pn = $("#pollNow");
  if (pn) pn.onclick = async () => { try { const r = await post("/monitor/poll", {}); toast(r.ok ? `เห็น AP ${r.aps} ตัว` : r.error, !r.ok); render(); } catch (e) { toast(e.message, true); } };
}

// ---------------------------------------------------------------- data
async function pageData(el, q) {
  const ms = await papi("/measurements");
  const kinds = [...new Set(ms.map(m => m.kind))];
  const fs = q.site || "", fk = q.kind || "";
  const rows = ms.filter(m => (!fs || m.site === +fs) && (!fk || m.kind === fk)).reverse();
  const n = v => v ?? "";
  el.innerHTML = `<div class="card"><div class="card-h row">
      <select class="select sm" id="fs" style="width:auto"><option value="">ทุกจุด</option>${S.cfg.sites.map(s => `<option value="${s.id}" ${+fs === s.id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select>
      <select class="select sm" id="fk" style="width:auto"><option value="">ทุกประเภท</option>${kinds.map(k => `<option ${k === fk ? "selected" : ""}>${esc(k)}</option>`).join("")}</select>
      <span class="small muted" style="margin-left:auto">${rows.length} รายการ</span></div>
    <div class="card-c scroll">${rows.length ? `<table class="t"><tr><th>เวลา</th><th>จุด</th><th>ช่วง</th><th>ประเภท</th><th>ชื่อ</th><th>RSSI</th><th>SNR</th><th>Mbps</th><th>ระยะ</th><th>ค่า</th><th>ผล</th><th>ที่มา</th><th></th></tr>
      ${rows.map(m => { const snr = m.snr ?? (m.rssi != null && m.noise != null ? m.rssi - m.noise : null);
        return `<tr><td class="small" style="white-space:nowrap">${fmtTs(m.ts)}</td><td>${esc(siteName(m.site))}</td><td>${m.phase === "baseline" ? "ก่อน" : "หลัง"}</td>
        <td>${esc(m.kind)}${m.extra?.side ? ` · ${esc(m.extra.side)}` : ""}${m.extra?.case ? ` · ${esc(m.extra.case)}` : ""}</td><td>${esc(m.label)}</td>
        <td>${n(m.rssi)}${m.extra?.rssi_estimated ? "*" : ""}</td><td>${n(snr)}</td><td>${n(m.tput_mbps)}</td><td>${n(m.distance_m)}</td><td>${n(m.value)}</td>
        <td>${m.ok == null ? "" : m.ok ? "✓" : "✗"}</td><td class="small muted">${esc(m.source)}</td>
        <td><button class="btn btn-ghost btn-sm" data-del="${m.id}" title="ลบ">${icon("trash-2")}</button></td></tr>`; }).join("")}</table>`
      : `<div class="empty"><div class="ic">${icon("table-2")}</div><h3>ยังไม่มีข้อมูล</h3>เริ่มที่หน้า "ทดสอบ"</div>`}</div></div>`;
  const nav = () => go("data", Object.fromEntries(Object.entries({ site: $("#fs").value, kind: $("#fk").value }).filter(([, v]) => v)));
  $("#fs").onchange = $("#fk").onchange = nav;
  $$("[data-del]", el).forEach(b => b.onclick = async () => {
    if (!confirm("ลบค่าวัดนี้?")) return;
    await papi(`/measurements/${b.dataset.del}`, { method: "DELETE" }); toast("ลบแล้ว"); render();
  });
}

// ---------------------------------------------------------------- report
async function pageReport(el) {
  await loadCore();
  const s = S.res.summary, total = S.res.ap.length + S.res.ise.length;
  el.innerHTML = `<div class="stack">
    <div class="row noprint"><a class="btn btn-primary" href="/api/p/${esc(S.slug)}/export.xlsx">${icon("file-spreadsheet")}Export Excel</a>
      <button class="btn btn-outline" onclick="print()">${icon("printer")}พิมพ์ / PDF</button></div>
    <div class="card"><div class="card-c">
      <div class="small muted">รายงานผลทดสอบ POC · ${new Date().toLocaleDateString("th-TH", { dateStyle: "long" })}</div>
      <h2 style="margin:4px 0 2px">${esc(S.cfg.name)}</h2><div class="muted">${esc(S.cfg.customer || "")} · ช่วงวัดผล ${esc(S.cfg.measure_window.start)} → ${esc(S.cfg.measure_window.end)}</div>
      <div class="row" style="margin:16px 0 8px">${ST_ORDER.map(k => `<span class="badge ${k}">${ST[k]} ${s[k] || 0}</span>`).join("")}</div>
      ${statusBar(s, total)}
    </div></div>
    <div class="card"><div class="card-h"><h3 class="card-t">จุดทดสอบ</h3></div><div class="card-c scroll"><table class="t"><tr><th>#</th><th>จุด</th><th>AP</th><th>ความสูง</th></tr>
      ${S.cfg.sites.map(x => `<tr><td>${x.id}</td><td>${esc(x.name)}</td><td>${esc(x.ap_model || "")}</td><td>${esc(x.height || "")}</td></tr>`).join("")}</table></div></div>
    <div class="card"><div class="card-h"><h3 class="card-t">ผลตามเกณฑ์</h3></div><div class="card-c scroll">${critTable(S.res)}</div></div>
    ${(S.cfg.ise_usecases || []).length ? `<div class="card"><div class="card-h"><h3 class="card-t">ISE</h3></div><div class="card-c scroll">${iseTable(S.res)}</div></div>` : ""}
  </div>`;
}

// ---------------------------------------------------------------- settings
function setPath(obj, path, val) {
  const ks = path.split("."); let o = obj;
  ks.slice(0, -1).forEach(k => { o = o[isNaN(k) ? k : +k]; });
  o[ks.at(-1)] = val;
}

async function pageSettings(el, q) {
  if (!S.edit) S.edit = JSON.parse(JSON.stringify({ ...S.cfg, _errors: undefined }));
  const E = S.edit, tab = q.tab || "general";
  E.monitor = E.monitor || { type: "none" };
  const tabs = [["general", "ทั่วไป"], ["sites", `จุดทดสอบ (${E.sites.length})`], ["criteria", `เกณฑ์ (${E.criteria.length})`], ["monitor", "Monitor AP"]];
  const inp = (path, val, type = "text", extra = "") => `<input class="input sm" data-p="${path}" data-t="${type}" type="${type === "refs" ? "text" : type}" value="${esc(Array.isArray(val) ? val.join(",") : val ?? "")}" ${extra}>`;
  let body = "";
  if (tab === "general") body = `<div class="fields" style="grid-template-columns:repeat(auto-fill,minmax(240px,1fr))">
    <div><label class="label">ชื่อโปรเจกต์</label>${inp("name", E.name)}</div>
    <div><label class="label">ลูกค้า</label>${inp("customer", E.customer)}</div>
    <div><label class="label">เริ่มวัดผล</label>${inp("measure_window.start", E.measure_window.start, "date")}</div>
    <div><label class="label">จบวัดผล (ใช้ตัดสินความเสถียร)</label>${inp("measure_window.end", E.measure_window.end, "date")}</div>
    <div><label class="label">iperf3 server สำหรับ Speed test</label>${inp("iperf_server", E.iperf_server, "text", 'placeholder="IP เครื่องที่ต่อสาย LAN เช่น 192.168.1.10"')}
      <div class="small muted" style="margin-top:4px">เครื่องนั้นรัน <code>iperf3 -s</code> หรือ APCheck.exe โหมด เครื่องปลายทาง · เว้นว่าง = เครื่องที่รัน AP Checker (แบบ 2 เครื่อง) หรือหา APCheck ในวงเดียวกันเอง (แบบเครื่องเดียว)</div></div></div>`;
  if (tab === "sites") body = `<div class="scroll"><table class="t"><tr><th>#</th><th>ชื่อจุด</th><th>AP ที่ใช้</th><th>ความสูง</th><th></th></tr>
    ${E.sites.map((s, i) => `<tr><td class="b">${s.id}</td><td>${inp(`sites.${i}.name`, s.name)}</td><td>${inp(`sites.${i}.ap_model`, s.ap_model)}</td><td>${inp(`sites.${i}.height`, s.height)}</td>
      <td><button class="btn btn-ghost btn-sm" data-delsite="${i}" title="ลบจุด">${icon("trash-2")}</button></td></tr>`).join("")}</table></div>
    <button class="btn btn-outline btn-sm" id="addSite" style="margin-top:12px">${icon("plus")}เพิ่มจุด</button>`;
  if (tab === "criteria") body = `<div class="scroll"><table class="t"><tr><th>#</th><th>หัวข้อ</th><th>ประเภท</th><th>ค่าเกณฑ์</th><th>ใช้กับจุด</th><th></th></tr>
    ${E.criteria.map((c, i) => `<tr><td style="width:60px">${inp(`criteria.${i}.no`, c.no, "no")}</td>
      <td style="min-width:200px">${inp(`criteria.${i}.title`, c.title)}<div class="small muted" style="margin-top:4px">${esc(c.target || "")}</div></td>
      <td class="small" style="min-width:130px">${esc(TYPES[c.type]?.name || c.type)}</td>
      <td style="min-width:170px">${(TYPES[c.type]?.p || []).map(([k, l, , t]) => `<label class="small muted">${l}</label>${inp(`criteria.${i}.${k}`, c[k], t || "number", 'data-crit="' + i + '"')}`).join("") || '<span class="small muted">—</span>'}</td>
      <td style="min-width:150px">${E.sites.map(s => `<label class="row small" style="gap:6px"><input type="checkbox" data-cs="${i}" value="${s.id}" ${c.sites.includes(s.id) ? "checked" : ""}>${esc(s.name)}</label>`).join("")}</td>
      <td><button class="btn btn-ghost btn-sm" data-delcrit="${i}" title="ลบเกณฑ์">${icon("trash-2")}</button></td></tr>`).join("")}</table></div>
    <div class="row" style="margin-top:12px"><select class="select sm" id="newType" style="width:auto">${Object.entries(TYPES).map(([k, v]) => `<option value="${k}">${v.name}</option>`).join("")}</select>
      <button class="btn btn-outline btn-sm" id="addCrit">${icon("plus")}เพิ่มเกณฑ์</button></div>
    ${(E.ise_usecases || []).length ? `<div class="small muted" style="margin-top:12px">ISE ${E.ise_usecases.length} use case — แก้ได้ในไฟล์ project.json</div>` : ""}`;
  if (tab === "monitor") {
    const m = E.monitor, targets = Object.entries(m.targets || {});
    body = `<div class="stack"><div class="tiles" style="grid-template-columns:repeat(auto-fill,minmax(200px,1fr))">
      ${[["none", "ปิด", "circle-off", "กรอกเหตุการณ์เอง"], ["ping", "Ping", "radar", "AP ทุกยี่ห้อ · รู้ว่าล่ม / กลับมา"], ["c9800", "Cisco C9800", "server", "SSH · uptime + client + reboot"]].map(([v, n, ic, d]) =>
        `<button type="button" class="tile ${m.type === v ? "on" : ""}" data-mtype="${v}"><span class="ic">${icon(ic)}</span><span class="t">${n}</span><span class="d">${d}</span></button>`).join("")}</div>
      ${m.type === "ping" ? `<div><label class="label">AP ที่จะ ping</label><table class="t"><tr><th>ชื่อ AP</th><th>IP</th><th></th></tr>
        ${targets.map(([n, ip], i) => `<tr><td><input class="input sm" data-tn="${i}" value="${esc(n)}"></td><td><input class="input sm" data-ti="${i}" value="${esc(ip)}"></td>
          <td><button class="btn btn-ghost btn-sm" data-deltg="${i}">${icon("trash-2")}</button></td></tr>`).join("")}</table>
        <button class="btn btn-outline btn-sm" id="addTg" style="margin-top:8px">${icon("plus")}เพิ่ม AP</button></div>` : ""}
      ${m.type === "c9800" ? `<div class="fields" style="grid-template-columns:repeat(auto-fill,minmax(200px,1fr))">
        <div><label class="label">Controller IP / host</label>${inp("monitor.host", m.host)}</div>
        <div><label class="label">Username (read-only)</label>${inp("monitor.username", m.username)}</div>
        <div><label class="label">ชื่อตัวแปรรหัสผ่านใน .env</label>${inp("monitor.password_env", m.password_env || "C9800_PASSWORD")}</div>
        <div><label class="label">SSH port</label>${inp("monitor.port", m.port || 22, "number")}</div></div>
        <div class="alert info">${icon("lock")}<div>รหัสผ่านไม่เก็บในหน้าเว็บ — ใส่ในไฟล์ <code>.env</code> ของเครื่อง Docker แล้ว restart</div></div>` : ""}
      ${m.type !== "none" ? `<div style="max-width:220px"><label class="label">poll ทุก (วินาที)</label>${inp("monitor.interval_s", m.interval_s || (m.type === "ping" ? 30 : 60), "number")}</div>` : ""}
    </div>`;
  }
  el.innerHTML = `<div class="card">
    <div class="tablist">${tabs.map(([id, l]) => `<button class="tab ${id === tab ? "on" : ""}" data-stab="${id}">${l}</button>`).join("")}</div>
    <div class="card-c" id="sbody">${body}</div>
    <div class="sticky-save"><button class="btn btn-primary" id="saveCfg">${icon("save")}บันทึกการตั้งค่า</button>
      <button class="btn btn-ghost" id="resetCfg">ยกเลิกการแก้</button><span class="small muted" id="saveMsg"></span></div></div>`;

  const rerender = () => pageSettings(el, { tab }).then(icons);
  $$("[data-stab]", el).forEach(b => b.onclick = () => go("settings", { tab: b.dataset.stab }));
  $$("[data-p]", el).forEach(i => i.onchange = () => {
    const t = i.dataset.t, v = t === "number" ? (i.value === "" ? null : +i.value) : t === "refs" ? i.value.split(/[ ,]+/).filter(Boolean).map(x => isNaN(x) ? x : +x) : t === "no" ? (isNaN(i.value) || i.value === "" ? i.value : +i.value) : i.value;
    setPath(E, i.dataset.p, v);
    if (i.dataset.crit != null) { const c = E.criteria[+i.dataset.crit]; c.target = TYPES[c.type].target(c); }
    if (i.dataset.p.endsWith(".no")) { /* keep compare refs pointing at renamed numbers is the author's job */ }
  });
  $$("[data-cs]", el).forEach(cb => cb.onchange = () => {
    const c = E.criteria[+cb.dataset.cs];
    c.sites = $$(`[data-cs="${cb.dataset.cs}"]`, el).filter(x => x.checked).map(x => +x.value);
  });
  const on = (sel, fn) => { const b = $(sel, el); if (b) b.onclick = fn; };
  on("#addSite", () => { const id = Math.max(0, ...E.sites.map(s => s.id)) + 1; E.sites.push({ id, name: `จุด ${id}`, ap_model: "", height: "" }); rerender(); });
  $$("[data-delsite]", el).forEach(b => b.onclick = () => {
    const s = E.sites[+b.dataset.delsite]; if (!confirm(`ลบ "${s.name}"? ค่าวัดของจุดนี้ยังอยู่ แต่จะไม่ถูกนับ`)) return;
    E.sites.splice(+b.dataset.delsite, 1); E.criteria.forEach(c => c.sites = c.sites.filter(x => x !== s.id)); rerender();
  });
  on("#addCrit", () => {
    const type = $("#newType").value, meta = TYPES[type];
    const nums = E.criteria.map(c => +c.no).filter(n => !isNaN(n));
    const c = { no: (nums.length ? Math.max(...nums) : 0) + 1, type, group: "", title: meta.name, sites: E.sites.map(s => s.id) };
    meta.p.forEach(([k, , d, t]) => c[k] = t === "refs" ? [] : d);
    if (type === "tput_min") { let n = 1; while (E.criteria.some(x => x.kind === `tput_${n}`)) n++; c.kind = `tput_${n}`; }
    c.target = meta.target(c); E.criteria.push(c); rerender();
  });
  $$("[data-delcrit]", el).forEach(b => b.onclick = () => { if (confirm("ลบเกณฑ์นี้?")) { E.criteria.splice(+b.dataset.delcrit, 1); rerender(); } });
  $$("[data-mtype]", el).forEach(b => b.onclick = () => {
    E.monitor = { ...E.monitor, type: b.dataset.mtype };
    if (b.dataset.mtype === "ping" && !E.monitor.targets) E.monitor.targets = { "AP-1": "" };
    rerender();
  });
  // only read the AP rows when the Monitor tab is on screen — elsewhere there are no inputs, and syncing would wipe the list
  const tgSync = () => { if (!$("[data-tn]", el) && !$("#addTg", el)) return; const ns = $$("[data-tn]", el).map(x => x.value.trim()), is = $$("[data-ti]", el).map(x => x.value.trim());
    E.monitor.targets = Object.fromEntries(ns.map((n, i) => [n, is[i]]).filter(([n]) => n)); };
  $$("[data-tn],[data-ti]", el).forEach(i => i.onchange = tgSync);
  on("#addTg", () => { tgSync(); E.monitor.targets[`AP-${Object.keys(E.monitor.targets).length + 1}`] = ""; rerender(); });
  $$("[data-deltg]", el).forEach(b => b.onclick = () => { tgSync(); delete E.monitor.targets[Object.keys(E.monitor.targets)[+b.dataset.deltg]]; rerender(); });
  on("#resetCfg", () => { S.edit = null; rerender(); toast("ยกเลิกการแก้แล้ว"); });
  on("#saveCfg", async () => {
    if (E.monitor?.type === "ping") tgSync();
    const out = JSON.parse(JSON.stringify(E)); delete out._errors;
    try { const r = await papi("/config", { method: "PUT", body: JSON.stringify(out) });
      S.cfg = await papi("/config"); S.edit = null; toast(`บันทึกแล้ว${out.monitor?.type !== "none" ? (r.monitor ? " · monitor ทำงาน" : " · monitor ยังไม่ทำงาน — ตรวจ IP / host") : ""}`);
      renderShell("settings"); await pageSettings($("#page"), { tab }); icons(); }
    catch (e) { $("#saveMsg").innerHTML = `<span style="color:var(--fail)">${esc(e.message)}</span>`; }
  });
}

// ---------------------------------------------------------------- boot
window.addEventListener("hashchange", render);
render();
