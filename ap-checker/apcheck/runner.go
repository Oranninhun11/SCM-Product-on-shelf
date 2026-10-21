package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sync"
	"time"
)

type Config struct {
	Server  string `json:"server"`  // manual endpoint IP[:port]; blank = auto-discover
	AppURL  string `json:"app_url"` // optional ap-checker, e.g. http://192.168.1.20:8080
	Project string `json:"project"` // ap-checker project slug
	Site    int    `json:"site"`    // ap-checker test point number
}

type State struct {
	Running   bool    `json:"running"`
	Phase     string  `json:"phase"` // wifi | ping | find | down | up | done | error
	Live      float64 `json:"live"`  // current gauge value (ms for ping, Mbps for speed)
	Mode      string  `json:"mode,omitempty"`
	Report    *Report `json:"report,omitempty"`
	Error     string  `json:"error,omitempty"`
	ErrorCode string  `json:"error_code,omitempty"`
}

type App struct {
	dir string

	mu     sync.Mutex
	cfg    Config
	st     State
	cancel context.CancelFunc

	srvCancel context.CancelFunc
	srvAwake  func()
	srvError  string
}

// dataDir: next to the exe (portable on a USB stick); falls back to the user profile when read-only.
func dataDir() string {
	if exe, err := os.Executable(); err == nil {
		d := filepath.Dir(exe)
		if f, err := os.CreateTemp(d, ".w"); err == nil {
			f.Close()
			os.Remove(f.Name())
			return d
		}
	}
	d, _ := os.UserConfigDir()
	d = filepath.Join(d, "APCheck")
	os.MkdirAll(d, 0o755)
	return d
}

func NewApp(dir string) *App {
	a := &App{dir: dir, cfg: Config{Site: 1}}
	if b, err := os.ReadFile(filepath.Join(dir, "apcheck.json")); err == nil {
		json.Unmarshal(b, &a.cfg)
	}
	return a
}

func (a *App) csvPath() string { return filepath.Join(a.dir, "APCheck-results.csv") }

func (a *App) SaveConfig(c Config) error {
	if c.Site < 1 {
		c.Site = 1
	}
	a.mu.Lock()
	a.cfg = c
	a.mu.Unlock()
	b, _ := json.MarshalIndent(c, "", "  ")
	return os.WriteFile(filepath.Join(a.dir, "apcheck.json"), b, 0o644)
}

func (a *App) Snapshot() (State, Config) {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.st, a.cfg
}

func (a *App) set(f func(*State)) {
	a.mu.Lock()
	f(&a.st)
	a.mu.Unlock()
}

func (a *App) Start(location string) error {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.st.Running {
		return errors.New("กำลังทดสอบอยู่")
	}
	ctx, cancel := context.WithCancel(context.Background())
	a.cancel = cancel
	a.st = State{Running: true, Phase: "wifi"}
	go a.run(ctx, location, a.cfg)
	return nil
}

func (a *App) Cancel() {
	a.mu.Lock()
	if a.cancel != nil {
		a.cancel()
	}
	a.mu.Unlock()
}

func (a *App) fail(code, msg string) {
	a.set(func(s *State) { *s = State{Phase: "error", Error: msg, ErrorCode: code} })
}

const wiredMsg = "เครื่องนี้ต่อสาย LAN อยู่ด้วย — Windows จะส่งข้อมูลทางสายแทน Wi-Fi ผลจะไม่ใช่ของ Wi-Fi · ถอดสาย LAN แล้วกดทดสอบใหม่"

var allowSelf = os.Getenv("APCHECK_ALLOW_SELF") == "1" // dev only: endpoint on the same machine

func (a *App) pickEndpoint(cfg Config) (*Endpoint, string) {
	if cfg.Server != "" {
		addr := cfg.Server
		if _, _, err := net.SplitHostPort(addr); err != nil {
			addr = net.JoinHostPort(addr, fmt.Sprint(SpeedPort))
		}
		host, _, _ := net.SplitHostPort(addr)
		if isLocalIP(host) && !allowSelf {
			return nil, "เครื่องปลายทางที่ตั้งไว้คือเครื่องนี้เอง — ผลจะไม่ผ่าน Wi-Fi"
		}
		return &Endpoint{Name: cfg.Server, Addr: addr}, ""
	}
	var best *Endpoint
	for _, e := range Discover(broadcastTargets(), 1500*time.Millisecond) {
		host, _, _ := net.SplitHostPort(e.Addr)
		if isLocalIP(host) && !allowSelf {
			continue
		}
		if best == nil || (best.OnWifi && !e.OnWifi) {
			best = &e
		}
	}
	return best, ""
}

func (a *App) run(ctx context.Context, location string, cfg Config) {
	defer func() {
		a.mu.Lock()
		a.st.Running = false
		a.cancel = nil
		a.mu.Unlock()
	}()
	r := &Report{Time: time.Now().Format("2006-01-02 15:04:05"), Location: location}

	// 1 · Wi-Fi
	scanDone := time.Now().Add(TriggerScan())
	w := ReadWifi()
	for i := 0; i < 3 && w.Connected && w.RSSI == 0 && w.Error == ""; i++ {
		w = ReadWifi() // macOS sometimes reports a bogus 0 dBm; the parser drops it, so read again
	}
	switch {
	case w.ErrorCode != "":
		a.fail(w.ErrorCode, w.Error)
		return
	case w.Error != "":
		a.fail("wifi", w.Error)
		return
	case !w.Connected:
		a.fail("not_connected", "เครื่องนี้ยังไม่ได้เชื่อมต่อ Wi-Fi — เชื่อม Wi-Fi ที่ต้องการทดสอบก่อน แล้วกดใหม่")
		return
	}
	r.Wifi = w

	// 2 · latency to gateway — only after the scan, which would show up as fake jitter / loss
	select {
	case <-ctx.Done():
		a.fail("cancelled", "ยกเลิกการทดสอบ")
		return
	case <-time.After(time.Until(scanDone)):
	}
	a.set(func(s *State) { s.Phase = "ping"; s.Live = 0 })
	gw, gwErr := Gateway()
	routeTarget := gw
	if gwErr != nil {
		routeTarget = "1.1.1.1"
	}
	wifiIPs := WifiIPs()
	if !viaWifi(routeTarget, wifiIPs) {
		a.fail("wired", wiredMsg)
		return
	}
	if err := gwErr; err != nil {
		r.PingError = err.Error()
	} else {
		p := PingSeries(ctx, gw, 20, 100*time.Millisecond, func(_ int, ms float64) {
			if ms == ms { // not NaN
				a.set(func(s *State) { s.Live = ms })
			}
		})
		r.Ping = &p
	}
	if ctx.Err() != nil {
		a.fail("cancelled", "ยกเลิกการทดสอบ")
		return
	}
	if w2 := ReadWifi(); w2.Connected && w2.Error == "" && w2.BSSID == w.BSSID && w2.RSSI != 0 {
		r.Wifi = w2 // fresh scan → current neighbour count
	}

	// 3 · speed: wired endpoint, else internet
	a.set(func(s *State) { s.Phase = "find"; s.Live = 0 })
	ep, note := a.pickEndpoint(cfg)
	if ep != nil {
		if host, _, _ := net.SplitHostPort(ep.Addr); !viaWifi(host, wifiIPs) {
			a.fail("wired", wiredMsg)
			return
		}
	}
	live := func(v float64) { a.set(func(s *State) { s.Live = v }) }
	measure := func(dir Direction) (float64, error) {
		if ep != nil {
			return MeasureSpeed(ctx, ep.Addr, dir, DefaultSpeedOpts, live)
		}
		return MeasureInternet(ctx, CloudflareBase, dir, DefaultSpeedOpts, live)
	}
	r.Mode, r.Endpoint, r.SpeedError = "internet", ep, note
	if ep != nil {
		r.Mode = "lan"
	}
	for _, step := range []struct {
		phase string
		dir   Direction
		out   *float64
	}{{"down", Download, &r.DownMbps}, {"up", Upload, &r.UpMbps}} {
		a.set(func(s *State) { s.Phase = step.phase; s.Live = 0; s.Mode = r.Mode })
		v, err := measure(step.dir)
		if ctx.Err() != nil {
			a.fail("cancelled", "ยกเลิกการทดสอบ")
			return
		}
		if err != nil && r.Mode == "lan" {
			// Endpoint vanished or blocked by its firewall → still give the customer a number.
			r.SpeedError = fmt.Sprintf("วัดกับเครื่องปลายทาง %s ไม่สำเร็จ (%v) — วัด internet แทน", ep.Name, err)
			r.Mode, r.Endpoint, ep = "internet", nil, nil
			r.DownMbps, r.UpMbps = 0, 0
			a.set(func(s *State) { s.Phase = "down"; s.Live = 0; s.Mode = "internet" })
			if v, err = measure(Download); err == nil {
				r.DownMbps = v
				a.set(func(s *State) { s.Phase = "up"; s.Live = 0 })
				r.UpMbps, err = measure(Upload)
			}
			if err != nil {
				r.Mode = "none"
				r.SpeedError += " · internet ก็ไม่ได้: " + err.Error()
			}
			break
		}
		if err != nil {
			r.Mode = "none"
			r.SpeedError = err.Error()
			break
		}
		*step.out = v
	}

	r.finalize()
	if err := appendCSV(a.csvPath(), r); err != nil {
		r.Advice = append(r.Advice, "บันทึกผลลงไฟล์ไม่ได้: "+err.Error())
	}
	if cfg.AppURL != "" && cfg.Project != "" {
		r.Uploaded = uploadToChecker(cfg, r)
	}
	a.set(func(s *State) { *s = State{Phase: "done", Report: r, Mode: r.Mode} })
}

// uploadToChecker posts one row to ap-checker as kind "apcheck" so it never mixes into POC criteria.
func uploadToChecker(cfg Config, r *Report) string {
	body := map[string]any{"site": cfg.Site, "phase": "poc", "kind": "apcheck", "label": r.Location,
		"source": "apcheck", "extra": r}
	if r.Wifi.RSSI != 0 {
		body["rssi"] = r.Wifi.RSSI
		if r.Wifi.Noise != 0 { // macOS only; ap-checker stores SNR as given, it doesn't derive it
			body["noise"], body["snr"] = r.Wifi.Noise, r.Wifi.RSSI-r.Wifi.Noise
		}
	}
	if r.Mode == "lan" {
		body["tput_mbps"] = float64(int(r.DownMbps*10)) / 10
	}
	b, _ := json.Marshal(body)
	u := fmt.Sprintf("%s/api/p/%s/measurements", trimSlash(cfg.AppURL), url.PathEscape(cfg.Project))
	c := http.Client{Timeout: 5 * time.Second}
	resp, err := c.Post(u, "application/json", bytes.NewReader(b))
	if err != nil {
		return "ส่งเข้า ap-checker ไม่ได้: " + err.Error()
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		var e struct {
			Detail any `json:"detail"` // a Thai string for 404 (project / point); a list for 422
		}
		json.NewDecoder(resp.Body).Decode(&e)
		if s, ok := e.Detail.(string); ok && s != "" {
			return fmt.Sprintf("ap-checker ไม่รับ: %s (ตั้งค่า → ส่งผลเข้า ap-checker)", s)
		}
		return fmt.Sprintf("ap-checker ไม่รับ (HTTP %d)", resp.StatusCode)
	}
	return "ส่งเข้า ap-checker แล้ว"
}

func trimSlash(s string) string {
	for len(s) > 0 && s[len(s)-1] == '/' {
		s = s[:len(s)-1]
	}
	return s
}

// ---------------------------------------------------------------- endpoint mode

func (a *App) StartServer() error {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.srvCancel != nil {
		return nil
	}
	tl, err := net.Listen("tcp", fmt.Sprintf(":%d", SpeedPort))
	if err != nil {
		return fmt.Errorf("เปิดพอร์ต %d ไม่ได้: %w", SpeedPort, err)
	}
	ul, err := net.ListenPacket("udp4", fmt.Sprintf(":%d", DiscoverPort))
	if err != nil {
		tl.Close()
		return fmt.Errorf("เปิดพอร์ต %d ไม่ได้: %w", DiscoverPort, err)
	}
	host, _ := os.Hostname()
	ctx, cancel := context.WithCancel(context.Background())
	a.srvCancel = cancel
	a.srvAwake = KeepAwake()
	srv := &SpeedServer{Name: host, OnWifi: HasWifiConnection}
	go func() {
		if err := srv.Serve(ctx, tl, ul); err != nil {
			a.mu.Lock()
			a.srvError = err.Error()
			a.mu.Unlock()
		}
	}()
	return nil
}

func (a *App) StopServer() {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.srvCancel != nil {
		a.srvCancel()
		a.srvCancel = nil
		a.srvAwake()
	}
}

func (a *App) ServerOn() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.srvCancel != nil
}

func localIPv4s() []string {
	var out []string
	addrs, _ := net.InterfaceAddrs()
	for _, ad := range addrs {
		if n, ok := ad.(*net.IPNet); ok && n.IP.To4() != nil && !n.IP.IsLoopback() && !n.IP.IsLinkLocalUnicast() {
			out = append(out, n.IP.String())
		}
	}
	return out
}
