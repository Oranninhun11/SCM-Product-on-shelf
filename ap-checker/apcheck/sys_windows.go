//go:build windows

package main

// Windows: wlanapi.dll + iphlpapi.dll called directly. No netsh text parsing, so the result is the
// same on Thai, English or any other display language, and nothing needs admin rights.

import (
	"errors"
	"fmt"
	"math"
	"net"
	"os/exec"
	"runtime"
	"syscall"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	wlanapi             = syscall.NewLazyDLL("wlanapi.dll")
	pWlanOpenHandle     = wlanapi.NewProc("WlanOpenHandle")
	pWlanCloseHandle    = wlanapi.NewProc("WlanCloseHandle")
	pWlanEnumInterfaces = wlanapi.NewProc("WlanEnumInterfaces")
	pWlanQueryInterface = wlanapi.NewProc("WlanQueryInterface")
	pWlanGetBssList     = wlanapi.NewProc("WlanGetNetworkBssList")
	pWlanScan           = wlanapi.NewProc("WlanScan")
	pWlanFreeMemory     = wlanapi.NewProc("WlanFreeMemory")

	iphlpapi         = syscall.NewLazyDLL("iphlpapi.dll")
	pGetBestRoute    = iphlpapi.NewProc("GetBestRoute")
	pIcmpCreateFile  = iphlpapi.NewProc("IcmpCreateFile")
	pIcmpCloseHandle = iphlpapi.NewProc("IcmpCloseHandle")
	pIcmpSendEcho    = iphlpapi.NewProc("IcmpSendEcho")

	pSetThreadExecutionState = syscall.NewLazyDLL("kernel32.dll").NewProc("SetThreadExecutionState")
)

const (
	errAccessDenied     = 5
	opcodeCurrentConn   = 7
	opcodeRSSI          = 0x10000102
	ifaceInfoSize       = 532 // WLAN_INTERFACE_INFO: GUID + WCHAR[256] + state
	ifaceStateConnected = 1
	dot11BssTypeAny     = 3
)

type wlanSession struct {
	h    uintptr
	guid []byte // 16-byte GUID of the first connected interface (or first interface)
	up   bool
}

func openWlan() (*wlanSession, error) {
	if err := wlanapi.Load(); err != nil {
		return nil, errors.New("เครื่องนี้ไม่มีบริการ Wi-Fi (WLAN AutoConfig)")
	}
	var negotiated uint32
	s := &wlanSession{}
	if r, _, _ := pWlanOpenHandle.Call(2, 0, uintptr(unsafe.Pointer(&negotiated)), uintptr(unsafe.Pointer(&s.h))); r != 0 {
		return nil, fmt.Errorf("WlanOpenHandle: %w", syscall.Errno(r))
	}
	var list unsafe.Pointer
	if r, _, _ := pWlanEnumInterfaces.Call(s.h, 0, uintptr(unsafe.Pointer(&list))); r != 0 {
		s.close()
		return nil, fmt.Errorf("WlanEnumInterfaces: %w", syscall.Errno(r))
	}
	defer pWlanFreeMemory.Call(uintptr(list))
	n := int(*(*uint32)(list))
	if n == 0 {
		s.close()
		return nil, errors.New("ไม่พบการ์ด Wi-Fi ในเครื่องนี้")
	}
	b := unsafe.Slice((*byte)(list), 8+n*ifaceInfoSize)
	pick := 0
	for i := range n {
		if le.Uint32(b[8+i*ifaceInfoSize+528:]) == ifaceStateConnected {
			pick, s.up = i, true
			break
		}
	}
	s.guid = append([]byte(nil), b[8+pick*ifaceInfoSize:8+pick*ifaceInfoSize+16]...)
	return s, nil
}

func (s *wlanSession) close() { pWlanCloseHandle.Call(s.h, 0) }

func (s *wlanSession) query(opcode uintptr) ([]byte, error) {
	var size uint32
	var data unsafe.Pointer
	r, _, _ := pWlanQueryInterface.Call(s.h, uintptr(unsafe.Pointer(&s.guid[0])), opcode, 0,
		uintptr(unsafe.Pointer(&size)), uintptr(unsafe.Pointer(&data)), 0)
	if r != 0 {
		return nil, syscall.Errno(r)
	}
	defer pWlanFreeMemory.Call(uintptr(data))
	return append([]byte(nil), unsafe.Slice((*byte)(data), size)...), nil
}

func (s *wlanSession) bssList() ([]BssEntry, error) {
	var p unsafe.Pointer
	r, _, _ := pWlanGetBssList.Call(s.h, uintptr(unsafe.Pointer(&s.guid[0])), 0, dot11BssTypeAny, 0, 0, uintptr(unsafe.Pointer(&p)))
	if r != 0 {
		return nil, syscall.Errno(r)
	}
	defer pWlanFreeMemory.Call(uintptr(p))
	return decodeBssList(append([]byte(nil), unsafe.Slice((*byte)(p), *(*uint32)(p))...))
}

func locationError(w WifiInfo) WifiInfo {
	w.ErrorCode = "location"
	w.Error = "Windows ปิดสิทธิ์ตำแหน่ง (Location) ไว้ — โปรแกรมเลยอ่านข้อมูล Wi-Fi ไม่ได้"
	return w
}

func ReadWifi() WifiInfo {
	s, err := openWlan()
	if err != nil {
		return WifiInfo{Error: err.Error()}
	}
	defer s.close()
	if !s.up {
		return WifiInfo{}
	}
	b, err := s.query(opcodeCurrentConn)
	if errors.Is(err, syscall.Errno(errAccessDenied)) {
		return locationError(WifiInfo{Connected: true})
	}
	if err != nil {
		return WifiInfo{Error: "อ่านสถานะ Wi-Fi ไม่ได้: " + err.Error()}
	}
	w, err := decodeConnAttrs(b)
	if err != nil {
		return WifiInfo{Error: err.Error()}
	}
	if w.Connected && w.SSID == "" && w.BSSID == "00:00:00:00:00:00" {
		return locationError(w) // Windows 11 24H2 blanks identity instead of failing
	}
	if rb, err := s.query(opcodeRSSI); err == nil && len(rb) >= 4 {
		w.RSSI = int(int32(le.Uint32(rb)))
	}
	if list, err := s.bssList(); err == nil {
		enrichFromBss(&w, list)
	} else if errors.Is(err, syscall.Errno(errAccessDenied)) {
		w = locationError(w)
	} else {
		enrichFromBss(&w, nil)
	}
	return w
}

// TriggerScan refreshes the BSS cache so the channel-neighbour count is current. It is async and
// returns how long to wait: drivers must finish within 4 s, and while scanning the radio leaves
// its channel, so a ping run during it measures our own scan, not the AP.
func TriggerScan() time.Duration {
	s, err := openWlan()
	if err != nil {
		return 0
	}
	defer s.close()
	if r, _, _ := pWlanScan.Call(s.h, uintptr(unsafe.Pointer(&s.guid[0])), 0, 0, 0); r != 0 {
		return 0
	}
	return 4 * time.Second
}

// HasWifiConnection: is any WLAN interface connected? Used to warn when the endpoint isn't wired.
func HasWifiConnection() bool {
	s, err := openWlan()
	if err != nil {
		return false
	}
	defer s.close()
	return s.up
}

func ipToDword(ip net.IP) uint32 { return le.Uint32(ip.To4()) } // IPAddr is network order in memory

func Gateway() (string, error) {
	var row [14]uint32 // MIB_IPFORWARDROW
	if r, _, _ := pGetBestRoute.Call(uintptr(ipToDword(net.IPv4(1, 1, 1, 1))), 0, uintptr(unsafe.Pointer(&row[0]))); r != 0 {
		return "", fmt.Errorf("ไม่พบเส้นทางออก (GetBestRoute %d)", r)
	}
	if row[3] == 0 {
		return "", errors.New("ไม่มี default gateway")
	}
	b := make(net.IP, 4)
	le.PutUint32(b, row[3])
	return b.String(), nil
}

// pingOnce returns RTT in ms, or NaN if lost. IcmpSendEcho needs no admin (unlike raw sockets).
func pingOnce(target string, timeout time.Duration) float64 {
	ip := net.ParseIP(target).To4()
	if ip == nil {
		return math.NaN()
	}
	h, _, _ := pIcmpCreateFile.Call()
	if h == 0 || h == ^uintptr(0) {
		return math.NaN()
	}
	defer pIcmpCloseHandle.Call(h)
	payload := make([]byte, 32)
	reply := make([]byte, 256)
	n, _, _ := pIcmpSendEcho.Call(h, uintptr(ipToDword(ip)), uintptr(unsafe.Pointer(&payload[0])), uintptr(len(payload)),
		0, uintptr(unsafe.Pointer(&reply[0])), uintptr(len(reply)), uintptr(timeout.Milliseconds()))
	if n == 0 || le.Uint32(reply[4:]) != 0 { // ICMP_ECHO_REPLY.Status
		return math.NaN()
	}
	return float64(le.Uint32(reply[8:])) // RoundTripTime, whole ms
}

func OpenLocationSettings() error {
	return exec.Command("cmd", "/c", "start", "", "ms-settings:privacy-location").Start()
}

func OpenBrowser(url string) error {
	return exec.Command("rundll32", "url.dll,FileProtocolHandler", url).Start()
}

// WifiIPs: IPv4 addresses on up Wi-Fi adapters (IfType 71 = IEEE 802.11).
func WifiIPs() []string {
	size := uint32(16 << 10)
	for range 3 {
		buf := make([]byte, size)
		aa := (*windows.IpAdapterAddresses)(unsafe.Pointer(&buf[0]))
		err := windows.GetAdaptersAddresses(windows.AF_INET, windows.GAA_FLAG_SKIP_ANYCAST|windows.GAA_FLAG_SKIP_MULTICAST|windows.GAA_FLAG_SKIP_DNS_SERVER, 0, aa, &size)
		if err == windows.ERROR_BUFFER_OVERFLOW {
			continue
		}
		if err != nil {
			return nil
		}
		var out []string
		for a := aa; a != nil; a = a.Next {
			if a.IfType != windows.IF_TYPE_IEEE80211 || a.OperStatus != windows.IfOperStatusUp {
				continue
			}
			for u := a.FirstUnicastAddress; u != nil; u = u.Next {
				if ip := u.Address.IP(); ip != nil && ip.To4() != nil {
					out = append(out, ip.String())
				}
			}
		}
		return out
	}
	return nil
}

// KeepAwake stops the PC sleeping while it is the endpoint (the display may still turn off).
// The request belongs to the calling OS thread, so it lives on one locked goroutine.
func KeepAwake() (release func()) {
	const esContinuous, esSystemRequired = 0x80000000, 0x00000001
	stop := make(chan struct{})
	go func() {
		runtime.LockOSThread()
		defer runtime.UnlockOSThread()
		pSetThreadExecutionState.Call(esContinuous | esSystemRequired)
		<-stop
		pSetThreadExecutionState.Call(esContinuous)
	}()
	return func() { close(stop) }
}
