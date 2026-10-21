# APCheck — ทดสอบ Wi-Fi แบบกดปุ่มเดียว (Windows / Mac)

วิธีใช้ฉบับลูกค้า: https://claude.ai/artifact/JTnDtgMBYchnaemyWhwhKc

`dist/APCheck.exe` (Windows) · `dist/APCheck-mac.zip` (Mac universal) ไฟล์เดียว ไม่ต้องติดตั้ง ไม่ต้องใช้สิทธิ์ admin · ดับเบิลคลิก → เปิดหน้าเว็บในเครื่อง → กด **เริ่มทดสอบ** (~30 วินาที)

| วัดอะไร | วิธี |
|---|---|
| สัญญาณ dBm · AP (BSSID) · คลื่น/ช่อง · Wi-Fi 4/5/6/7 · link rate · AP อื่นในช่องเดียวกัน | `wlanapi.dll` โดยตรง (ไม่ parse `netsh` → ใช้ได้ทุกภาษาของ Windows) |
| ความหน่วง / jitter / หลุด ไป gateway | `IcmpSendEcho` 20 ครั้ง (ไม่ต้อง admin) |
| ดาวน์โหลด / อัปโหลด | ไปเครื่องปลายทาง (4 TCP streams × 8 วิ ตัด 1.5 วิแรก) · ไม่มีปลายทาง → internet (Cloudflare) ติดป้ายชัด |

ผล: เกรด **ดี / พอใช้ / ควรแก้** + คำแนะนำภาษาไทย · บันทึกต่อท้าย `APCheck-results.csv` ข้าง exe (เปิดด้วย Excel ได้)

## เครื่องปลายทาง (วัดความเร็ว Wi-Fi จริง)
exe ตัวเดียวกัน เปิดบน PC ที่**ต่อสาย LAN** → กด **เครื่องปลายทาง** (หรือ `APCheck.exe -server`) → Windows ถาม Firewall กด **Allow** (ต้องใช้ admin ครั้งแรก)
เครื่อง Wi-Fi จะหาเจอเองด้วย UDP broadcast (พอร์ต 5203) · ถ้า Wi-Fi อยู่คนละ VLAN กับสาย broadcast ข้ามไม่ได้ → ใส่ IP ที่ ตั้งค่า
agent ของ ap-checker ใช้เครื่องปลายทางนี้แทน `iperf3 -s` ได้ (หาเจอเองตอนรัน Docker + agent บน Mac เครื่องเดียว) · เปิดอยู่จะไม่ปิดตัวเองและกันเครื่อง sleep
พอร์ต: TCP 5202 (ทดสอบ) · UDP 5203 (ค้นหา) · หน้าเว็บ 127.0.0.1:5280 (เฉพาะในเครื่อง)

## กันผลหลอก
- **เสียบสาย LAN อยู่ด้วย** → Windows ส่งทางสาย → โปรแกรมเช็ค source IP เทียบกับการ์ด Wi-Fi แล้วไม่ยอมทดสอบ
- **Windows 11 24H2 ปิด Location** → อ่าน SSID/BSSID ไม่ได้ → ขึ้นปุ่มเปิดหน้าตั้งค่า Location
- ปลายทางเป็นเครื่องตัวเอง → ไม่ใช้ (loopback) · ปลายทางต่อ Wi-Fi → เตือนว่าค่าจะต่ำกว่าจริง
- วัดกับปลายทางไม่สำเร็จ → วัด internet แทน + บอกเหตุผล
- Cloudflare ตอบ 429 ถ้ากดติดกันหลายสิบครั้ง → ข้อความให้รอ 1–2 นาที (ใช้เครื่องปลายทางไม่ติด)

## ส่งผลเข้า ap-checker (ทีม SCM)
ตั้งค่า → ส่งผลเข้า ap-checker → URL + project + จุดที่ → แต่ละครั้ง POST `kind: "apcheck"` (ไม่ปนกับเกณฑ์ POC; ดูได้ที่ ข้อมูลที่วัด)

## Build / พัฒนา (Mac)
```
./build.sh 0.1.0                 # go test + cross-compile → dist/APCheck.exe
APCHECK_FAKE_WIFI=1 go run .     # ลอง UI บน Mac (Wi-Fi ปลอม)
APCHECK_ALLOW_SELF=1             # dev: ยอมให้ปลายทางเป็นเครื่องตัวเอง
```

## Mac
อ่าน Wi-Fi จาก `system_profiler` (~5 วิ/ครั้ง, ไม่ต้องขอสิทธิ์) · ได้ Noise/SNR เพิ่ม · ชื่อ Wi-Fi/BSSID เป็น `<redacted>` (macOS 14.4+ ต้องมี Location ซึ่งต้องเป็น .app ที่ sign) → แสดง "ระบบซ่อนชื่อเครือข่าย" · เช็คสาย LAN จาก `networksetup -listallhardwareports`
ทดสอบจริงบน macOS 26.5 แล้ว (21 ต.ค. 2026): −62 dBm / SNR 25 dB / ch149 · 451/424 Mbps internet

## ข้อจำกัด
- 🟡 **ยังไม่ได้รันบน Windows จริง** — ส่วน wlanapi / ICMP / GetAdaptersAddresses ผ่าน `go vet` + unit test ของการถอด struct เท่านั้น
- exe ไม่ได้ sign → SmartScreen ขึ้น "Windows protected your PC" → More info → Run anyway
- เกณฑ์เกรดเป็นของ office ทั่วไป (สัญญาณ ≥ −65 ดี · ≥ −72 พอใช้ · ความเร็ว ≥ 100 ดี · ≥ 30 พอใช้ · ping หาย 0 ดี · 1/20 พอใช้) ไม่ใช่เกณฑ์ POC · ไม่มีเครื่องปลายทาง → ความเร็ว internet ไม่นับเข้าเกรดรวม
- ping ละเอียดระดับ ms (ข้อจำกัด IcmpSendEcho) · Windows ไม่ให้ noise floor → ไม่มี SNR
- Wi-Fi บนเครื่องจะ scan ทุกครั้งที่เริ่มทดสอบ (นับ AP ในช่องเดียวกัน)
