//go:build darwin

package main

// macOS: Wi-Fi from `system_profiler SPAirPortDataType` (~5 s per read, no permission needed;
// the name/BSSID come back "<redacted>" without Location permission). APCHECK_FAKE_WIFI=1 = fixed
// connection for UI work.

import (
	"errors"
	"math"
	"net"
	"os"
	"os/exec"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

func ReadWifi() WifiInfo {
	if os.Getenv("APCHECK_FAKE_WIFI") == "1" {
		w := WifiInfo{Connected: true, SSID: "SCM-Test", BSSID: "aa:bb:cc:11:22:33", Phy: "Wi-Fi 6 (802.11ax)",
			RSSI: -58 - int(time.Now().Unix()%5), Quality: 84, RxMbps: 1201, TxMbps: 864}
		enrichFromBss(&w, []BssEntry{{BSSID: w.BSSID, FreqMHz: 5180}, {BSSID: "x", FreqMHz: 5180}})
		return w
	}
	if macWifiDevice() == "" {
		return WifiInfo{Error: "ไม่พบการ์ด Wi-Fi ในเครื่องนี้"}
	}
	out, err := exec.Command("system_profiler", "SPAirPortDataType").Output()
	if err != nil {
		return WifiInfo{Error: "อ่านสถานะ Wi-Fi ไม่ได้: " + err.Error()}
	}
	return parseMacProfiler(string(out))
}

func TriggerScan() time.Duration { return 0 } // system_profiler lists neighbours from the system's own scan cache

var (
	wifiDevOnce sync.Once
	wifiDev     string
)

// macWifiDevice: the BSD name of the Wi-Fi port (usually en0) from `networksetup -listallhardwareports`.
func macWifiDevice() string {
	wifiDevOnce.Do(func() {
		out, _ := exec.Command("networksetup", "-listallhardwareports").Output()
		lines := strings.Split(string(out), "\n")
		for i, l := range lines {
			if strings.TrimSpace(l) == "Hardware Port: Wi-Fi" && i+1 < len(lines) {
				wifiDev = strings.TrimSpace(strings.TrimPrefix(strings.TrimSpace(lines[i+1]), "Device:"))
			}
		}
	})
	return wifiDev
}

func WifiIPs() []string {
	ifc, err := net.InterfaceByName(macWifiDevice())
	if err != nil {
		return nil
	}
	addrs, _ := ifc.Addrs()
	var out []string
	for _, a := range addrs {
		if n, ok := a.(*net.IPNet); ok && n.IP.To4() != nil {
			out = append(out, n.IP.String())
		}
	}
	return out
}

func HasWifiConnection() bool { return len(WifiIPs()) > 0 }

var reGateway = regexp.MustCompile(`gateway:\s*(\S+)`)

func Gateway() (string, error) {
	out, err := exec.Command("route", "-n", "get", "default").Output()
	if err != nil {
		return "", err
	}
	m := reGateway.FindSubmatch(out)
	if m == nil {
		return "", errors.New("ไม่มี default gateway")
	}
	return string(m[1]), nil
}

var reTime = regexp.MustCompile(`time=([\d.]+)`)

func pingOnce(target string, timeout time.Duration) float64 {
	out, _ := exec.Command("ping", "-c", "1", "-W", strconv.Itoa(int(timeout.Milliseconds())), target).Output()
	m := reTime.FindSubmatch(out)
	if m == nil {
		return math.NaN()
	}
	v, _ := strconv.ParseFloat(string(m[1]), 64)
	return v
}

func OpenLocationSettings() error {
	return exec.Command("open", "x-apple.systempreferences:com.apple.preference.security?Privacy_LocationServices").Start()
}

func OpenBrowser(url string) error { return exec.Command("open", url).Start() }

// KeepAwake stops the Mac idle-sleeping while it is the endpoint.
func KeepAwake() (release func()) {
	c := exec.Command("caffeinate", "-i", "-w", strconv.Itoa(os.Getpid()))
	if c.Start() != nil {
		return func() {}
	}
	return func() { c.Process.Kill(); c.Wait() }
}
