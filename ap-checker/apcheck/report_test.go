package main

import (
	"bytes"
	"encoding/csv"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestFinalizeGoodSpot(t *testing.T) {
	r := &Report{Wifi: WifiInfo{Connected: true, RSSI: -55, Band: "5 GHz"},
		Ping: &PingResult{AvgMs: 3, LossPct: 0}, Mode: "lan", DownMbps: 400, UpMbps: 300}
	r.finalize()
	if r.Grades.Overall != Good {
		t.Fatalf("want Good, got %+v", r.Grades)
	}
	if len(r.Advice) != 1 || !strings.Contains(r.Advice[0], "ใช้งานได้ดี") {
		t.Fatalf("good spot advice: %v", r.Advice)
	}
}

func TestFinalizeWeakCrowded24(t *testing.T) {
	r := &Report{Wifi: WifiInfo{Connected: true, RSSI: -78, Band: "2.4 GHz", SameChannelAPs: 4},
		Ping: &PingResult{AvgMs: 45, LossPct: 5}, Mode: "internet", DownMbps: 20}
	r.finalize()
	if r.Grades.Overall != Poor || r.Grades.Signal != Poor {
		t.Fatalf("want Poor, got %+v", r.Grades)
	}
	all := strings.Join(r.Advice, "\n")
	for _, want := range []string{"สัญญาณอ่อน", "2.4 GHz", "4 ตัว", "ไม่นิ่ง", "internet"} {
		if !strings.Contains(all, want) {
			t.Errorf("advice missing %q:\n%s", want, all)
		}
	}
}

func TestFinalizeNoSpeed(t *testing.T) {
	r := &Report{Wifi: WifiInfo{Connected: true, RSSI: -60}, Ping: &PingResult{AvgMs: 5}, Mode: "none"}
	r.finalize()
	if r.Grades.Speed != Unknown || r.Grades.Overall != Good {
		t.Fatalf("speed must be Unknown and not drag overall: %+v", r.Grades)
	}
}

func TestFinalizeSlowInternetDoesNotBlameWifi(t *testing.T) {
	r := &Report{Wifi: WifiInfo{Connected: true, RSSI: -55, Band: "5 GHz"},
		Ping: &PingResult{AvgMs: 3}, Mode: "internet", DownMbps: 12}
	r.finalize()
	if r.Grades.Speed != Poor || r.Grades.Overall != Good {
		t.Fatalf("slow ISP: speed tile Poor but Wi-Fi verdict Good, got %+v", r.Grades)
	}
}

func TestAppendCSVLinkRateFallsBackToTx(t *testing.T) {
	p := filepath.Join(t.TempDir(), "r.csv")
	appendCSV(p, &Report{Wifi: WifiInfo{Connected: true, TxMbps: 576}, Mode: "none"}) // macOS gives Tx only
	rows, err := readHistory(p, 1)
	if err != nil || len(rows) != 1 || rows[0]["link_mbps"] != "576" {
		t.Fatalf("link_mbps: %v %v", rows, err)
	}
}

func TestAppendCSVWritesBOMHeaderOnce(t *testing.T) {
	p := filepath.Join(t.TempDir(), "r.csv")
	r := &Report{Time: "2026-10-20 10:00", Location: "ห้องประชุม 2", Wifi: WifiInfo{Connected: true, SSID: "SCM", RSSI: -60},
		Ping: &PingResult{AvgMs: 3}, Mode: "lan", DownMbps: 321.4}
	r.finalize()
	for range 2 {
		if err := appendCSV(p, r); err != nil {
			t.Fatal(err)
		}
	}
	raw, _ := os.ReadFile(p)
	if !bytes.HasPrefix(raw, []byte("\xEF\xBB\xBF")) {
		t.Fatal("missing UTF-8 BOM (Excel shows Thai as garbage without it)")
	}
	rows, err := csv.NewReader(bytes.NewReader(raw[3:])).ReadAll()
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 3 || rows[1][1] != "ห้องประชุม 2" || rows[2][0] != "2026-10-20 10:00" {
		t.Fatalf("bad rows: %v", rows)
	}
	hist, err := readHistory(p, 10)
	if err != nil || len(hist) != 2 || hist[0]["location"] != "ห้องประชุม 2" {
		t.Fatalf("history: %v %v", hist, err)
	}
}
