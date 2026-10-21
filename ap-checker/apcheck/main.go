// APCheck — one-button Wi-Fi test for a customer PC. Double-click → browser opens → press ทดสอบ.
// Same exe, endpoint mode (on a wired PC) = the far end for the LAN speed test.
package main

import (
	"embed"
	"encoding/json"
	"flag"
	"fmt"
	"io/fs"
	"net"
	"net/http"
	"os"
	"sync/atomic"
	"time"
)

//go:embed ui
var uiFS embed.FS

var version = "dev"

const uiPort = 5280

func main() {
	serverFlag := flag.Bool("server", false, "start in endpoint mode (run on a wired PC)")
	noBrowser := flag.Bool("no-browser", false, "don't open the browser")
	flag.Parse()

	ln, err := net.Listen("tcp", fmt.Sprintf("127.0.0.1:%d", uiPort))
	if err != nil { // already running → just bring its page up
		OpenBrowser(fmt.Sprintf("http://127.0.0.1:%d/", uiPort))
		return
	}
	app := NewApp(dataDir())
	if *serverFlag {
		app.StartServer()
	}

	var lastSeen atomic.Int64
	lastSeen.Store(time.Now().Unix())
	http.Handle("/", http.FileServerFS(must(fs.Sub(uiFS, "ui"))))
	api := func(path string, h func(r *http.Request) (any, error)) {
		http.HandleFunc(path, func(w http.ResponseWriter, r *http.Request) {
			if !sameOrigin(r) {
				http.Error(w, "forbidden", 403)
				return
			}
			lastSeen.Store(time.Now().Unix())
			v, err := h(r)
			w.Header().Set("Content-Type", "application/json; charset=utf-8")
			if err != nil {
				w.WriteHeader(400)
				v = map[string]string{"error": err.Error()}
			}
			json.NewEncoder(w).Encode(v)
		})
	}

	// Wi-Fi is read in the background: a read takes ~5 s on macOS and must not block the page.
	// nil until the first read lands, so the page says "reading" rather than "not connected".
	var wifiCache atomic.Pointer[WifiInfo]
	go func() {
		for {
			if st, _ := app.Snapshot(); !st.Running { // don't poke the radio mid-test
				w := ReadWifi()
				wifiCache.Store(&w)
			}
			time.Sleep(time.Second)
		}
	}()

	host, _ := os.Hostname()
	api("/api/state", func(r *http.Request) (any, error) {
		st, cfg := app.Snapshot()
		out := map[string]any{"state": st, "config": cfg, "server_on": app.ServerOn(), "host": host,
			"ips": localIPv4s(), "version": version,
			"wifi": wifiCache.Load()}
		return out, nil
	})
	api("/api/test", func(r *http.Request) (any, error) {
		var body struct{ Location string }
		json.NewDecoder(r.Body).Decode(&body)
		return map[string]bool{"ok": true}, app.Start(body.Location)
	})
	api("/api/cancel", func(r *http.Request) (any, error) { app.Cancel(); return map[string]bool{"ok": true}, nil })
	api("/api/config", func(r *http.Request) (any, error) {
		var c Config
		if err := json.NewDecoder(r.Body).Decode(&c); err != nil {
			return nil, err
		}
		return c, app.SaveConfig(c)
	})
	api("/api/server/start", func(r *http.Request) (any, error) {
		return map[string]any{"wifi": HasWifiConnection()}, app.StartServer()
	})
	api("/api/server/stop", func(r *http.Request) (any, error) { app.StopServer(); return map[string]bool{"ok": true}, nil })
	api("/api/open-location", func(r *http.Request) (any, error) { return map[string]bool{"ok": true}, OpenLocationSettings() })
	api("/api/history", func(r *http.Request) (any, error) { return readHistory(app.csvPath(), 20) })
	http.HandleFunc("/results.csv", func(w http.ResponseWriter, r *http.Request) {
		if !sameOrigin(r) {
			http.Error(w, "forbidden", 403)
			return
		}
		w.Header().Set("Content-Disposition", `attachment; filename="APCheck-results.csv"`)
		http.ServeFile(w, r, app.csvPath())
	})

	// No console window on Windows → quit once the page has been closed for a while.
	// 3 min, because Chrome throttles hidden tabs' timers to ~1/min. Never while it is the
	// endpoint: that PC sits unattended for the whole survey (Edge also sleeps idle tabs);
	// running the exe again reopens this page to stop it.
	go func() {
		for range time.Tick(15 * time.Second) {
			if !app.ServerOn() && time.Now().Unix()-lastSeen.Load() > 180 {
				os.Exit(0)
			}
		}
	}()

	if !*noBrowser {
		OpenBrowser(fmt.Sprintf("http://127.0.0.1:%d/", uiPort))
	}
	http.Serve(ln, nil)
}

// sameOrigin blocks other web pages from driving the local API (CSRF / DNS rebinding).
func sameOrigin(r *http.Request) bool {
	self := fmt.Sprintf("127.0.0.1:%d", uiPort)
	if r.Host != self && r.Host != fmt.Sprintf("localhost:%d", uiPort) {
		return false
	}
	o := r.Header.Get("Origin")
	return o == "" || o == "http://"+r.Host
}

func must[T any](v T, err error) T {
	if err != nil {
		panic(err)
	}
	return v
}
