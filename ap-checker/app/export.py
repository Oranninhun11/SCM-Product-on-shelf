"""Results → .xlsx for the customer sign-off pack."""
from __future__ import annotations

import io
import json

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

NAVY = "1F3864"
FILL = {"PASS": "C6EFCE", "FAIL": "FFC7CE", "RECORD": "DDEBF7", "RUNNING": "FFEB9C", "PENDING": "EDEDED"}
STATUS_TH = {"PASS": "ผ่าน", "FAIL": "ไม่ผ่าน", "RECORD": "บันทึกค่า", "RUNNING": "กำลังวัด", "PENDING": "รอข้อมูล"}


def _header(ws, cols):
    ws.append(cols)
    for c in ws[ws.max_row]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=NAVY)
        c.alignment = Alignment(vertical="center", wrap_text=True)


def _status_cell(ws, row, col, status):
    cell = ws.cell(row=row, column=col, value=STATUS_TH.get(status, status))
    cell.fill = PatternFill("solid", fgColor=FILL.get(status, "FFFFFF"))
    cell.font = Font(bold=True)


def build_xlsx(cfg, result, measurements, events, snapshots) -> bytes:
    wb = Workbook()
    site_name = {s["id"]: s["name"] for s in cfg["sites"]}
    crit = {c["no"]: c for c in cfg["criteria"]}

    ws = wb.active
    ws.title = "สรุปผล AP"
    ws.append([cfg["name"] + " — ผลทดสอบตามเกณฑ์ที่ตกลงกับลูกค้า"])
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws.append([])
    _header(ws, ["#", "หมวด", "หัวข้อทดสอบ", "เกณฑ์", "จุด", "ผล", "ค่าที่วัดได้", "รายละเอียด"])
    for r in result["ap"]:
        c = crit[r["no"]]
        ws.append([r["no"], c["group"], c["title"], c["target"], site_name[r["site"]], "", r["value"], r["detail"]])
        _status_cell(ws, ws.max_row, 6, r["status"])
    for col, w in zip("ABCDEFGH", (5, 14, 34, 26, 18, 11, 40, 44)):
        ws.column_dimensions[col].width = w

    ws = wb.create_sheet("สรุปผล ISE")
    _header(ws, ["#", "Use case", "ทดสอบด้วย", "ผ่าน (บวก)", "ต้องไม่ผ่าน (ลบ)", "ผล", "สถานะบวก/ลบ", "หลักฐาน"])
    for u, r in zip(cfg.get("ise_usecases", []), result["ise"]):
        ws.append([u["no"], u["title"], u["with"], u["positive"], u["negative"], "", r["value"], r["detail"]])
        _status_cell(ws, ws.max_row, 6, r["status"])
    for col, w in zip("ABCDEFGH", (5, 22, 34, 34, 34, 11, 22, 40)):
        ws.column_dimensions[col].width = w

    ws = wb.create_sheet("ข้อมูลวัด")
    cols = ["id", "ts", "site", "phase", "kind", "label", "rssi", "noise", "snr", "tput_mbps",
            "distance_m", "value", "ok", "source", "note", "extra"]
    _header(ws, cols)
    for m in measurements:
        ws.append([(json.dumps(m[k], ensure_ascii=False) if m.get(k) else None) if k == "extra" else m.get(k)
                   for k in cols])

    ws = wb.create_sheet("เหตุการณ์ controller")
    _header(ws, ["ts", "ap_name", "type", "detail"])
    for e in events:
        ws.append([e["ts"], e["ap_name"], e["type"], e["detail"]])

    ws = wb.create_sheet("AP snapshots")
    _header(ws, ["ts", "ap_name", "uptime_s", "join_uptime_s", "clients"])
    for s in snapshots:
        ws.append([s["ts"], s["ap_name"], s["uptime_s"], s["join_uptime_s"], s["clients"]])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
