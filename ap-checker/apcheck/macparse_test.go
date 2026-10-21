package main

import (
	"os"
	"testing"
)

func TestParseMacProfiler(t *testing.T) {
	b, err := os.ReadFile("testdata/macos_system_profiler.txt")
	if err != nil {
		t.Fatal(err)
	}
	w := parseMacProfiler(string(b))
	if !w.Connected || w.RSSI != -59 || w.Noise != -80 || w.Channel != 5 || w.Band != "2.4 GHz" {
		t.Fatalf("bad current link: %+v", w)
	}
	if w.Phy != "Wi-Fi 6 (802.11ax)" || w.TxMbps != 162 {
		t.Fatalf("bad phy/rate: %+v", w)
	}
	if w.SSID != "" {
		t.Fatalf("<redacted> must not be shown as a name, got %q", w.SSID)
	}
	// The fixture has exactly one other network on 2.4 GHz channel 5.
	if w.SameChannelAPs != 1 {
		t.Fatalf("same-channel count: %d", w.SameChannelAPs)
	}
}

func TestParseMacProfilerZeroDbmAndSameChannel(t *testing.T) {
	txt := `      Status: Connected
          Current Network Information:
            Office:
              PHY Mode: 802.11ac
              Channel: 36 (5GHz, 80MHz)
              Signal / Noise: 0 dBm / 0 dBm
              Transmit Rate: 866
          Other Local Wi-Fi Networks:
            A:
              Channel: 36 (5GHz, 80MHz)
            B:
              Channel: 36 (5GHz, 20MHz)
            C:
              Channel: 36 (6GHz, 160MHz)
            D:
              Channel: 44 (5GHz, 80MHz)
`
	w := parseMacProfiler(txt)
	if !w.Connected || w.SSID != "Office" || w.RSSI != 0 || w.Band != "5 GHz" || w.Phy != "Wi-Fi 5 (802.11ac)" {
		t.Fatalf("bad parse: %+v", w)
	}
	if w.SameChannelAPs != 2 {
		t.Fatalf("want 2 on 5 GHz ch36 (6 GHz ch36 is a different channel), got %d", w.SameChannelAPs)
	}
	if got := parseMacProfiler("Wi-Fi:\n  Status: Off\n"); got.Connected {
		t.Fatal("no current network → not connected")
	}
}
