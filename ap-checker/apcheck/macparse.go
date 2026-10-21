package main

// Pure parser for macOS `system_profiler SPAirPortDataType` (kept OS-independent so it is tested anywhere).
// Since macOS 14.4 the SSID/BSSID read as "<redacted>" unless the program holds Location permission.

import (
	"regexp"
	"strconv"
	"strings"
)

var (
	reMacSignal  = regexp.MustCompile(`(-?\d+)\s*dBm\s*/\s*(-?\d+)\s*dBm`)
	reMacChannel = regexp.MustCompile(`^(\d+)\s*\(([\d.]+)GHz`)
)

func indent(line string) int { return len(line) - len(strings.TrimLeft(line, " ")) }

func macField(block []string, name string) string {
	for _, l := range block {
		if t := strings.TrimSpace(l); strings.HasPrefix(t, name+":") {
			return strings.TrimSpace(strings.TrimPrefix(t, name+":"))
		}
	}
	return ""
}

func macBandChannel(v string) (string, int) {
	m := reMacChannel.FindStringSubmatch(v)
	if m == nil {
		return "", 0
	}
	ch, _ := strconv.Atoi(m[1])
	if m[2] == "2" {
		m[2] = "2.4" // macOS prints "2GHz"; Windows path and the advice use "2.4 GHz"
	}
	return m[2] + " GHz", ch
}

var macPhy = map[string]string{"802.11n": phyName(7), "802.11ac": phyName(8), "802.11ax": phyName(10), "802.11be": phyName(11)}

func parseMacProfiler(text string) WifiInfo {
	lines := strings.Split(text, "\n")
	cur := -1
	for i, l := range lines {
		if strings.TrimSpace(l) == "Current Network Information:" {
			cur = i
			break
		}
	}
	if cur < 0 || cur+1 >= len(lines) {
		return WifiInfo{}
	}
	nameLine := lines[cur+1]
	var block []string
	for _, l := range lines[cur+2:] {
		if strings.TrimSpace(l) == "" {
			continue
		}
		if indent(l) <= indent(nameLine) {
			break
		}
		block = append(block, l)
	}
	w := WifiInfo{Connected: true}
	if n := strings.TrimSuffix(strings.TrimSpace(nameLine), ":"); n != "<redacted>" {
		w.SSID = n
	}
	if p := macField(block, "PHY Mode"); macPhy[p] != "" {
		w.Phy = macPhy[p]
	} else {
		w.Phy = p
	}
	if m := reMacSignal.FindStringSubmatch(macField(block, "Signal / Noise")); m != nil {
		if rssi, _ := strconv.Atoi(m[1]); rssi < 0 { // macOS intermittently reports a bogus "0 dBm"
			w.RSSI = rssi
			w.Noise, _ = strconv.Atoi(m[2])
		}
	}
	w.Band, w.Channel = macBandChannel(macField(block, "Channel"))
	w.TxMbps, _ = strconv.Atoi(macField(block, "Transmit Rate"))

	// Neighbours: every "Channel:" under "Other Local Wi-Fi Networks:" that matches ours.
	for i, l := range lines {
		if strings.TrimSpace(l) != "Other Local Wi-Fi Networks:" {
			continue
		}
		for _, n := range lines[i+1:] {
			if strings.TrimSpace(n) == "" {
				continue
			}
			if indent(n) <= indent(l) {
				break
			}
			if t := strings.TrimSpace(n); strings.HasPrefix(t, "Channel:") {
				if b, ch := macBandChannel(strings.TrimSpace(strings.TrimPrefix(t, "Channel:"))); b == w.Band && ch == w.Channel && ch != 0 {
					w.SameChannelAPs++
				}
			}
		}
		break
	}
	return w
}
