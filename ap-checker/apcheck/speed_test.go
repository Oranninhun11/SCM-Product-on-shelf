package main

import (
	"context"
	"net"
	"strconv"
	"testing"
	"time"
)

func startTestServer(t *testing.T) (tcpAddr string, udpPort int) {
	t.Helper()
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	srv := &SpeedServer{Name: "TEST-PC", OnWifi: func() bool { return true }}
	tl, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	ul, err := net.ListenPacket("udp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	go srv.Serve(ctx, tl, ul)
	return tl.Addr().String(), ul.LocalAddr().(*net.UDPAddr).Port
}

func TestDownloadAndUploadOverLoopback(t *testing.T) {
	addr, _ := startTestServer(t)
	opt := SpeedOpts{Streams: 2, Duration: 1500 * time.Millisecond, Warmup: 300 * time.Millisecond}
	var ticks int
	down, err := MeasureSpeed(context.Background(), addr, Download, opt, func(float64) { ticks++ })
	if err != nil {
		t.Fatal(err)
	}
	up, err := MeasureSpeed(context.Background(), addr, Upload, opt, nil)
	if err != nil {
		t.Fatal(err)
	}
	// Loopback is many Gbps; anything under 100 Mbps means the accounting is broken.
	if down < 100 || up < 100 {
		t.Fatalf("implausible loopback speed: down %.0f up %.0f Mbps", down, up)
	}
	if ticks == 0 {
		t.Fatal("progress callback never fired")
	}
}

func TestMeasureSpeedCancel(t *testing.T) {
	addr, _ := startTestServer(t)
	ctx, cancel := context.WithTimeout(context.Background(), 200*time.Millisecond)
	defer cancel()
	start := time.Now()
	_, err := MeasureSpeed(ctx, addr, Download, SpeedOpts{Streams: 2, Duration: 5 * time.Second, Warmup: 100 * time.Millisecond}, nil)
	if err == nil {
		t.Fatal("cancelled run must return an error")
	}
	if time.Since(start) > 2*time.Second {
		t.Fatal("cancel did not stop the run promptly")
	}
}

func TestDiscover(t *testing.T) {
	addr, udpPort := startTestServer(t)
	eps := Discover([]string{"127.0.0.1:" + strconv.Itoa(udpPort)}, 500*time.Millisecond)
	if len(eps) != 1 {
		t.Fatalf("want 1 endpoint, got %+v", eps)
	}
	e := eps[0]
	if e.Name != "TEST-PC" || e.Addr != addr || !e.OnWifi {
		t.Fatalf("bad endpoint: %+v (server at %s)", e, addr)
	}
}

func TestIsLocalIP(t *testing.T) {
	if !isLocalIP("127.0.0.1") {
		t.Fatal("loopback is local")
	}
	if isLocalIP("203.0.113.9") {
		t.Fatal("TEST-NET-3 is not local")
	}
}

func TestRouteCheck(t *testing.T) {
	if got := localIPFor("127.0.0.1"); got != "127.0.0.1" {
		t.Fatalf("localIPFor loopback = %q", got)
	}
	// No Wi-Fi adapter list (non-Windows / unknown) → never block the test.
	if !viaWifi("127.0.0.1", nil) {
		t.Fatal("unknown adapter list must not block")
	}
	if viaWifi("127.0.0.1", []string{"192.168.1.50"}) {
		t.Fatal("source IP not on a Wi-Fi adapter must be reported as wired")
	}
	if !viaWifi("127.0.0.1", []string{"192.168.1.50", "127.0.0.1"}) {
		t.Fatal("source IP on the Wi-Fi adapter is fine")
	}
}
