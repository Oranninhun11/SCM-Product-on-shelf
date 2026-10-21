package main

import (
	"cmp"
	"encoding/csv"
	"fmt"
	"io"
	"os"
	"strconv"
	"strings"
)

type Grades struct {
	Signal  Grade `json:"signal"`
	Latency Grade `json:"latency"`
	Loss    Grade `json:"loss"`
	Speed   Grade `json:"speed"`
	Overall Grade `json:"overall"`
}

type Report struct {
	Time       string      `json:"time"`
	Location   string      `json:"location"`
	Wifi       WifiInfo    `json:"wifi"`
	Ping       *PingResult `json:"ping,omitempty"`
	PingError  string      `json:"ping_error,omitempty"`
	Mode       string      `json:"mode"` // lan | internet | none
	Endpoint   *Endpoint   `json:"endpoint,omitempty"`
	DownMbps   float64     `json:"down_mbps"`
	UpMbps     float64     `json:"up_mbps"`
	SpeedError string      `json:"speed_error,omitempty"`
	Grades     Grades      `json:"grades"`
	Advice     []string    `json:"advice"`
	Uploaded   string      `json:"uploaded,omitempty"` // ap-checker result line
}

func (r *Report) finalize() {
	g := Grades{Signal: Unknown, Latency: Unknown, Loss: Unknown, Speed: Unknown}
	if r.Wifi.RSSI != 0 {
		g.Signal = GradeRSSI(r.Wifi.RSSI)
	}
	if r.Ping != nil {
		g.Loss = GradeLoss(r.Ping.LossPct)
		if r.Ping.Received > 0 || r.Ping.Sent == 0 {
			g.Latency = GradeLatency(r.Ping.AvgMs)
		}
	}
	if r.Mode != "none" && r.DownMbps > 0 {
		g.Speed = GradeSpeed(r.DownMbps)
	}
	speedForVerdict := g.Speed
	if r.Mode == "internet" { // the ISP package, not the AP — a slow line must not fail the Wi-Fi
		speedForVerdict = Unknown
	}
	g.Overall = Overall(g.Signal, g.Latency, g.Loss, speedForVerdict)
	r.Grades = g
	r.Advice = advise(r)
}

func advise(r *Report) []string {
	var a []string
	w := r.Wifi
	switch r.Grades.Signal {
	case Poor:
		a = append(a, fmt.Sprintf("สัญญาณอ่อน (%d dBm) — อยู่ไกล AP หรือมีผนังกั้น ลองย้ายเข้าใกล้ AP หรือพิจารณาเพิ่ม AP บริเวณนี้", w.RSSI))
	case Fair:
		a = append(a, fmt.Sprintf("สัญญาณพอใช้ (%d dBm) — งานทั่วไปได้ แต่ video call อาจสะดุด", w.RSSI))
	}
	if w.Band == "2.4 GHz" {
		a = append(a, "เครื่องเชื่อมอยู่คลื่น 2.4 GHz ซึ่งช้าและแออัด — ถ้า AP มี 5 GHz ควรให้เครื่องใช้ 5 GHz")
	}
	if w.SameChannelAPs >= 3 {
		a = append(a, fmt.Sprintf("มี AP อื่น %d ตัวใช้ช่องสัญญาณเดียวกัน — ช่องแออัด ควรให้ผู้ดูแลจัดช่องใหม่", w.SameChannelAPs))
	}
	if r.Grades.Loss == Poor || r.Grades.Latency == Poor {
		loss := 0.0
		if r.Ping != nil {
			loss = r.Ping.LossPct
		}
		a = append(a, fmt.Sprintf("การเชื่อมต่อไม่นิ่ง (หลุด %.0f%%) — มีสัญญาณรบกวน หรือ AP รับภาระหนัก", loss))
	}
	if r.Mode == "internet" {
		a = append(a, "ความเร็วที่แสดงคือ internet ไม่ใช่ Wi-Fi ล้วน — ถ้าต่ำ อาจเป็นที่แพ็กเกจหรือผู้ให้บริการ")
	} else if r.Mode == "lan" && r.Grades.Speed == Poor {
		a = append(a, fmt.Sprintf("ความเร็ว Wi-Fi ต่ำ (%.0f Mbps) — ดูสัญญาณและช่องแออัดด้านบน", r.DownMbps))
	}
	if len(a) == 0 {
		a = append(a, "Wi-Fi จุดนี้ใช้งานได้ดี")
	}
	return a
}

// ---------------------------------------------------------------- CSV history

var csvHeader = []string{"time", "location", "overall", "ssid", "bssid", "band", "channel", "rssi_dbm", "phy",
	"link_mbps", "same_channel_aps", "gateway", "ping_avg_ms", "jitter_ms", "loss_pct", "mode", "endpoint",
	"down_mbps", "up_mbps", "advice"}

func f1(v float64) string { return strconv.FormatFloat(v, 'f', 1, 64) }

func appendCSV(path string, r *Report) error {
	_, statErr := os.Stat(path)
	fh, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return err
	}
	defer fh.Close()
	w := csv.NewWriter(fh)
	if os.IsNotExist(statErr) {
		fh.WriteString("\xEF\xBB\xBF")
		w.Write(csvHeader)
	}
	ov, _ := r.Grades.Overall.MarshalText()
	var gw, avg, jit, loss, ep string
	if r.Ping != nil {
		gw, avg, jit, loss = r.Ping.Target, f1(r.Ping.AvgMs), f1(r.Ping.JitterMs), f1(r.Ping.LossPct)
	}
	if r.Endpoint != nil {
		ep = r.Endpoint.Name + " " + r.Endpoint.Addr
	}
	w.Write([]string{r.Time, r.Location, string(ov), r.Wifi.SSID, r.Wifi.BSSID, r.Wifi.Band, strconv.Itoa(r.Wifi.Channel),
		strconv.Itoa(r.Wifi.RSSI), r.Wifi.Phy, strconv.Itoa(cmp.Or(r.Wifi.RxMbps, r.Wifi.TxMbps)), strconv.Itoa(r.Wifi.SameChannelAPs),
		gw, avg, jit, loss, r.Mode, ep, f1(r.DownMbps), f1(r.UpMbps), strings.Join(r.Advice, " | ")})
	w.Flush()
	return w.Error()
}

// readHistory returns the newest `limit` rows, newest first, keyed by header.
func readHistory(path string, limit int) ([]map[string]string, error) {
	fh, err := os.Open(path)
	if os.IsNotExist(err) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	defer fh.Close()
	bom := make([]byte, 3)
	if _, err := io.ReadFull(fh, bom); err != nil || string(bom) != "\xEF\xBB\xBF" {
		fh.Seek(0, io.SeekStart)
	}
	rd := csv.NewReader(fh)
	rd.FieldsPerRecord = -1
	rows, err := rd.ReadAll()
	if err != nil || len(rows) < 2 {
		return nil, err
	}
	head := rows[0]
	var out []map[string]string
	for i := len(rows) - 1; i >= 1 && len(out) < limit; i-- {
		m := map[string]string{}
		for j, k := range head {
			if j < len(rows[i]) {
				m[k] = rows[i][j]
			}
		}
		out = append(out, m)
	}
	return out, nil
}
