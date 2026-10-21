package main

// Pure decoding of wlanapi.dll structs (x64 layout). Kept free of syscalls so it is tested on any OS.

import (
	"encoding/binary"
	"errors"
	"fmt"
)

type WifiInfo struct {
	Connected      bool   `json:"connected"`
	SSID           string `json:"ssid,omitempty"`
	BSSID          string `json:"bssid,omitempty"`
	Phy            string `json:"phy,omitempty"`
	Band           string `json:"band,omitempty"`
	Channel        int    `json:"channel,omitempty"`
	FreqMHz        int    `json:"freq_mhz,omitempty"`
	RSSI           int    `json:"rssi,omitempty"`
	Noise          int    `json:"noise,omitempty"` // macOS only; Windows gives no noise floor
	RSSIEstimated  bool   `json:"rssi_estimated,omitempty"`
	Quality        int    `json:"quality,omitempty"`
	RxMbps         int    `json:"rx_mbps,omitempty"`
	TxMbps         int    `json:"tx_mbps,omitempty"`
	SameChannelAPs int    `json:"same_channel_aps"`
	Error          string `json:"error,omitempty"`
	ErrorCode      string `json:"error_code,omitempty"`
}

type BssEntry struct {
	SSID    string
	BSSID   string
	RSSI    int
	FreqMHz int
}

const (
	connAttrsSize = 604 // WLAN_CONNECTION_ATTRIBUTES
	bssEntrySize  = 360 // WLAN_BSS_ENTRY
)

var le = binary.LittleEndian

func mac(b []byte) string {
	return fmt.Sprintf("%02x:%02x:%02x:%02x:%02x:%02x", b[0], b[1], b[2], b[3], b[4], b[5])
}

// DOT11_SSID: ULONG length + 32 bytes.
func ssid(b []byte) string {
	n := int(le.Uint32(b))
	if n > 32 {
		n = 32
	}
	return string(b[4 : 4+n])
}

func phyName(t uint32) string {
	switch t {
	case 4:
		return "802.11a"
	case 5:
		return "802.11b"
	case 6:
		return "802.11g"
	case 7:
		return "Wi-Fi 4 (802.11n)"
	case 8:
		return "Wi-Fi 5 (802.11ac)"
	case 10:
		return "Wi-Fi 6 (802.11ax)"
	case 11:
		return "Wi-Fi 7 (802.11be)"
	}
	return ""
}

func decodeConnAttrs(b []byte) (WifiInfo, error) {
	if len(b) < connAttrsSize {
		return WifiInfo{}, errors.New("WLAN_CONNECTION_ATTRIBUTES too short")
	}
	// isState: wlan_interface_state_connected = 1
	if le.Uint32(b[0:]) != 1 {
		return WifiInfo{}, nil
	}
	return WifiInfo{
		Connected: true,
		SSID:      ssid(b[520:]),
		BSSID:     mac(b[560:]),
		Phy:       phyName(le.Uint32(b[568:])),
		Quality:   int(le.Uint32(b[576:])),
		RxMbps:    int(le.Uint32(b[580:]) / 1000),
		TxMbps:    int(le.Uint32(b[584:]) / 1000),
	}, nil
}

func decodeBssList(b []byte) ([]BssEntry, error) {
	if len(b) < 8 {
		return nil, errors.New("WLAN_BSS_LIST too short")
	}
	n := int(le.Uint32(b[4:]))
	if len(b) < 8+n*bssEntrySize {
		return nil, errors.New("WLAN_BSS_LIST truncated")
	}
	out := make([]BssEntry, n)
	for i := range out {
		e := b[8+i*bssEntrySize:]
		out[i] = BssEntry{
			SSID:    ssid(e[0:]),
			BSSID:   mac(e[40:]),
			RSSI:    int(int32(le.Uint32(e[56:]))),
			FreqMHz: int(le.Uint32(e[92:]) / 1000),
		}
	}
	return out, nil
}

func freqToBandChannel(mhz int) (string, int) {
	switch {
	case mhz == 2484:
		return "2.4 GHz", 14
	case mhz >= 2412 && mhz < 2484:
		return "2.4 GHz", (mhz - 2407) / 5
	case mhz >= 5150 && mhz < 5925:
		return "5 GHz", (mhz - 5000) / 5
	case mhz >= 5925 && mhz <= 7125:
		return "6 GHz", (mhz - 5950) / 5
	}
	return "", 0
}

// enrichFromBss fills band/channel/neighbours from the scan cache. RSSI from the interface
// query is preferred; the scan value is a fallback, and signal quality the last resort.
func enrichFromBss(w *WifiInfo, list []BssEntry) {
	for _, e := range list {
		if e.BSSID != w.BSSID {
			continue
		}
		w.FreqMHz = e.FreqMHz
		w.Band, w.Channel = freqToBandChannel(e.FreqMHz)
		if w.RSSI == 0 {
			w.RSSI = e.RSSI
		}
	}
	if w.FreqMHz != 0 {
		for _, e := range list {
			if e.BSSID != w.BSSID && e.FreqMHz == w.FreqMHz {
				w.SameChannelAPs++
			}
		}
	}
	if w.RSSI == 0 && w.Quality > 0 {
		w.RSSI = w.Quality/2 - 100
		w.RSSIEstimated = true
	}
}
