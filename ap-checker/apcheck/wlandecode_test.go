package main

import (
	"encoding/binary"
	"testing"
)

// buildConnAttrs lays out a WLAN_CONNECTION_ATTRIBUTES buffer the way wlanapi.dll does on x64.
func buildConnAttrs(state uint32, ssid string, bssid [6]byte, phy, quality, rxKbps, txKbps uint32) []byte {
	b := make([]byte, connAttrsSize)
	le := binary.LittleEndian
	le.PutUint32(b[0:], state)
	le.PutUint32(b[520:], uint32(len(ssid)))
	copy(b[524:], ssid)
	copy(b[560:], bssid[:])
	le.PutUint32(b[568:], phy)
	le.PutUint32(b[576:], quality)
	le.PutUint32(b[580:], rxKbps)
	le.PutUint32(b[584:], txKbps)
	return b
}

func TestDecodeConnAttrs(t *testing.T) {
	b := buildConnAttrs(1, "SCM-Guest", [6]byte{0xaa, 0xbb, 0xcc, 0x01, 0x02, 0x03}, 10, 78, 1201000, 864000)
	c, err := decodeConnAttrs(b)
	if err != nil {
		t.Fatal(err)
	}
	if !c.Connected || c.SSID != "SCM-Guest" || c.BSSID != "aa:bb:cc:01:02:03" {
		t.Fatalf("bad identity: %+v", c)
	}
	if c.Phy != "Wi-Fi 6 (802.11ax)" || c.Quality != 78 || c.RxMbps != 1201 || c.TxMbps != 864 {
		t.Fatalf("bad link: %+v", c)
	}
}

func TestDecodeConnAttrsDisconnectedAndShort(t *testing.T) {
	c, err := decodeConnAttrs(buildConnAttrs(0, "", [6]byte{}, 0, 0, 0, 0))
	if err != nil || c.Connected {
		t.Fatalf("want disconnected, got %+v %v", c, err)
	}
	if _, err := decodeConnAttrs(make([]byte, 100)); err == nil {
		t.Fatal("short buffer must error")
	}
}

func buildBssEntry(ssid string, bssid [6]byte, rssi int32, freqKHz uint32) []byte {
	b := make([]byte, bssEntrySize)
	le := binary.LittleEndian
	le.PutUint32(b[0:], uint32(len(ssid)))
	copy(b[4:], ssid)
	copy(b[40:], bssid[:])
	le.PutUint32(b[56:], uint32(rssi))
	le.PutUint32(b[92:], freqKHz)
	return b
}

func TestDecodeBssList(t *testing.T) {
	entries := [][]byte{
		buildBssEntry("SCM", [6]byte{1, 2, 3, 4, 5, 6}, -58, 5180000),
		buildBssEntry("Neighbor", [6]byte{9, 9, 9, 9, 9, 9}, -81, 5180000),
		buildBssEntry("Other", [6]byte{7, 7, 7, 7, 7, 7}, -70, 2437000),
	}
	b := make([]byte, 8)
	binary.LittleEndian.PutUint32(b[4:], uint32(len(entries)))
	for _, e := range entries {
		b = append(b, e...)
	}
	list, err := decodeBssList(b)
	if err != nil {
		t.Fatal(err)
	}
	if len(list) != 3 || list[0].BSSID != "01:02:03:04:05:06" || list[0].RSSI != -58 || list[0].FreqMHz != 5180 {
		t.Fatalf("bad list: %+v", list)
	}
	if list[2].SSID != "Other" || list[2].FreqMHz != 2437 {
		t.Fatalf("bad entry 2: %+v", list[2])
	}
}

func TestFreqToBandChannel(t *testing.T) {
	cases := []struct {
		mhz  int
		band string
		ch   int
	}{
		{2412, "2.4 GHz", 1}, {2437, "2.4 GHz", 6}, {2484, "2.4 GHz", 14},
		{5180, "5 GHz", 36}, {5745, "5 GHz", 149},
		{5955, "6 GHz", 1}, {6115, "6 GHz", 33},
	}
	for _, c := range cases {
		band, ch := freqToBandChannel(c.mhz)
		if band != c.band || ch != c.ch {
			t.Errorf("%d MHz: got %s ch%d want %s ch%d", c.mhz, band, ch, c.band, c.ch)
		}
	}
}

func TestEnrichFromBss(t *testing.T) {
	w := WifiInfo{Connected: true, BSSID: "01:02:03:04:05:06", Quality: 80}
	list := []BssEntry{
		{BSSID: "01:02:03:04:05:06", RSSI: -58, FreqMHz: 5180},
		{BSSID: "09:09:09:09:09:09", RSSI: -81, FreqMHz: 5180},
		{BSSID: "0a:0a:0a:0a:0a:0a", RSSI: -60, FreqMHz: 5200},
	}
	enrichFromBss(&w, list)
	if w.Band != "5 GHz" || w.Channel != 36 || w.SameChannelAPs != 1 || w.RSSI != -58 {
		t.Fatalf("bad enrich: %+v", w)
	}
	// RSSI from the interface query wins over the cached scan value.
	w2 := WifiInfo{Connected: true, BSSID: "01:02:03:04:05:06", RSSI: -61}
	enrichFromBss(&w2, list)
	if w2.RSSI != -61 {
		t.Fatalf("interface RSSI must be kept, got %d", w2.RSSI)
	}
	// No RSSI anywhere → estimate from signal quality.
	w3 := WifiInfo{Connected: true, BSSID: "ff:ff:ff:ff:ff:ff", Quality: 70}
	enrichFromBss(&w3, list)
	if w3.RSSI != -65 || !w3.RSSIEstimated {
		t.Fatalf("want estimated -65, got %+v", w3)
	}
}
