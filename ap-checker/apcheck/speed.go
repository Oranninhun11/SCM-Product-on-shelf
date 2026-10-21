package main

// LAN throughput engine + endpoint discovery. Replaces iperf3 so the customer installs nothing:
// the same exe runs as the wired endpoint ("server") or as the Wi-Fi client.
//
// Wire protocol (TCP, one line header per stream):
//   "DOWN <ms>\n"            server streams data for <ms>, then closes
//   "UP <ms> <warmup_ms>\n"  client streams data, half-closes; server replies "<bytes> <nanos>\n"
//                            counted after its own warmup
// Discovery (UDP): "APCHECK?" → "APCHECK! <tcp_port> <on_wifi 0|1> <name>"

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	SpeedPort    = 5202
	DiscoverPort = 5203
	chunk        = 128 << 10
)

type Direction int

const (
	Download Direction = iota
	Upload
)

type SpeedOpts struct {
	Streams  int
	Duration time.Duration
	Warmup   time.Duration // TCP slow-start is excluded from the result
}

var DefaultSpeedOpts = SpeedOpts{Streams: 4, Duration: 8 * time.Second, Warmup: 1500 * time.Millisecond}

type Endpoint struct {
	Name   string `json:"name"`
	Addr   string `json:"addr"`
	OnWifi bool   `json:"on_wifi"`
}

// ---------------------------------------------------------------- server

type SpeedServer struct {
	Name   string
	OnWifi func() bool // the endpoint should be wired; the client warns when it is not
}

func (s *SpeedServer) Serve(ctx context.Context, tl net.Listener, ul net.PacketConn) error {
	go func() { <-ctx.Done(); tl.Close(); ul.Close() }()
	go s.answerDiscovery(ul, tl.Addr().(*net.TCPAddr).Port)
	for {
		c, err := tl.Accept()
		if err != nil {
			if ctx.Err() != nil {
				return nil
			}
			return err
		}
		go s.handle(c)
	}
}

func (s *SpeedServer) answerDiscovery(ul net.PacketConn, tcpPort int) {
	buf := make([]byte, 64)
	for {
		n, from, err := ul.ReadFrom(buf)
		if err != nil {
			return
		}
		if string(buf[:n]) != "APCHECK?" {
			continue
		}
		wifi := 0
		if s.OnWifi != nil && s.OnWifi() {
			wifi = 1
		}
		ul.WriteTo([]byte(fmt.Sprintf("APCHECK! %d %d %s", tcpPort, wifi, s.Name)), from)
	}
}

func (s *SpeedServer) handle(c net.Conn) {
	defer c.Close()
	c.SetReadDeadline(time.Now().Add(5 * time.Second))
	r := bufio.NewReader(c)
	line, err := r.ReadString('\n')
	if err != nil {
		return
	}
	c.SetReadDeadline(time.Time{})
	f := strings.Fields(line)
	ms := func(i int) time.Duration {
		if i >= len(f) {
			return 0
		}
		v, _ := strconv.Atoi(f[i])
		return time.Duration(min(max(v, 0), 60_000)) * time.Millisecond
	}
	switch {
	case len(f) >= 2 && f[0] == "DOWN":
		buf := make([]byte, chunk)
		end := time.Now().Add(ms(1))
		c.SetWriteDeadline(end.Add(3 * time.Second))
		for time.Now().Before(end) {
			if _, err := c.Write(buf); err != nil {
				return
			}
		}
	case len(f) >= 3 && f[0] == "UP":
		warm := ms(2)
		buf := make([]byte, chunk)
		var start, warmAt time.Time
		var counted int64
		c.SetReadDeadline(time.Now().Add(ms(1) + 10*time.Second))
		for {
			n, err := r.Read(buf)
			now := time.Now()
			if n > 0 {
				if start.IsZero() {
					start = now
				}
				if now.Sub(start) >= warm {
					if warmAt.IsZero() {
						warmAt = now
					} else {
						counted += int64(n)
					}
				}
			}
			if err != nil {
				if !errors.Is(err, io.EOF) {
					return
				}
				var nanos int64
				if !warmAt.IsZero() {
					nanos = now.Sub(warmAt).Nanoseconds()
				}
				fmt.Fprintf(c, "%d %d\n", counted, nanos)
				return
			}
		}
	}
}

// ---------------------------------------------------------------- client

// MeasureSpeed returns Mbps over the post-warmup window. progress (optional) gets a live
// Mbps reading roughly every 250 ms for the gauge.
func MeasureSpeed(ctx context.Context, addr string, dir Direction, o SpeedOpts, progress func(float64)) (float64, error) {
	conns := make([]net.Conn, 0, o.Streams)
	defer func() {
		for _, c := range conns {
			c.Close()
		}
	}()
	d := net.Dialer{Timeout: 3 * time.Second}
	for range o.Streams {
		c, err := d.DialContext(ctx, "tcp", addr)
		if err != nil {
			return 0, fmt.Errorf("ต่อเครื่องปลายทางไม่ได้ (%s): %w", addr, err)
		}
		conns = append(conns, c)
	}
	stop := context.AfterFunc(ctx, func() {
		for _, c := range conns {
			c.Close()
		}
	})
	defer stop()

	var total atomic.Int64
	done := make(chan struct{})
	go func() { // live gauge
		t := time.NewTicker(250 * time.Millisecond)
		defer t.Stop()
		last, lastT := int64(0), time.Now()
		for {
			select {
			case <-done:
				return
			case now := <-t.C:
				cur := total.Load()
				if progress != nil {
					progress(float64(cur-last) * 8 / now.Sub(lastT).Seconds() / 1e6)
				}
				last, lastT = cur, now
			}
		}
	}()
	defer close(done)

	var mbps float64
	var err error
	if dir == Download {
		mbps, err = download(conns, o, &total)
	} else {
		mbps, err = upload(conns, o, &total)
	}
	if ctx.Err() != nil {
		return 0, ctx.Err()
	}
	return mbps, err
}

func download(conns []net.Conn, o SpeedOpts, total *atomic.Int64) (float64, error) {
	var wg sync.WaitGroup
	errs := make(chan error, len(conns))
	for _, c := range conns {
		if _, err := fmt.Fprintf(c, "DOWN %d\n", o.Duration.Milliseconds()); err != nil {
			return 0, err
		}
		wg.Add(1)
		go func(c net.Conn) {
			defer wg.Done()
			c.SetReadDeadline(time.Now().Add(o.Duration + 10*time.Second))
			buf := make([]byte, chunk)
			for {
				n, err := c.Read(buf)
				total.Add(int64(n))
				if err != nil {
					if !errors.Is(err, io.EOF) {
						errs <- err
					}
					return
				}
			}
		}(c)
	}
	start := time.Now()
	time.Sleep(o.Warmup)
	warmBytes, warmT := total.Load(), time.Now()
	wg.Wait()
	select {
	case err := <-errs:
		return 0, err
	default:
	}
	secs := time.Since(warmT).Seconds()
	if secs <= 0 || time.Since(start) < o.Duration/2 {
		return 0, errors.New("เครื่องปลายทางตัดการเชื่อมต่อเร็วผิดปกติ")
	}
	return float64(total.Load()-warmBytes) * 8 / secs / 1e6, nil
}

func upload(conns []net.Conn, o SpeedOpts, total *atomic.Int64) (float64, error) {
	var wg sync.WaitGroup
	rates := make([]float64, len(conns))
	errs := make([]error, len(conns))
	for i, c := range conns {
		if _, err := fmt.Fprintf(c, "UP %d %d\n", o.Duration.Milliseconds(), o.Warmup.Milliseconds()); err != nil {
			return 0, err
		}
		wg.Add(1)
		go func(i int, c net.Conn) {
			defer wg.Done()
			buf := make([]byte, chunk)
			end := time.Now().Add(o.Duration)
			c.SetDeadline(end.Add(10 * time.Second))
			for time.Now().Before(end) {
				n, err := c.Write(buf)
				total.Add(int64(n))
				if err != nil {
					errs[i] = err
					return
				}
			}
			if tc, ok := c.(*net.TCPConn); ok {
				tc.CloseWrite()
			}
			var bytes, nanos int64
			if _, err := fmt.Fscan(bufio.NewReader(c), &bytes, &nanos); err != nil {
				errs[i] = fmt.Errorf("เครื่องปลายทางไม่ส่งผล: %w", err)
				return
			}
			if nanos > 0 {
				rates[i] = float64(bytes) * 8 / (float64(nanos) / 1e9) / 1e6
			}
		}(i, c)
	}
	wg.Wait()
	var sum float64
	for i := range conns {
		if errs[i] != nil {
			return 0, errs[i]
		}
		sum += rates[i]
	}
	return sum, nil
}

// ---------------------------------------------------------------- discovery

// broadcastTargets = limited broadcast + each interface's directed broadcast (Windows sends
// 255.255.255.255 out of one interface only).
func broadcastTargets() []string {
	port := strconv.Itoa(DiscoverPort)
	out := []string{"255.255.255.255:" + port}
	ifs, _ := net.Interfaces()
	for _, ifc := range ifs {
		if ifc.Flags&net.FlagUp == 0 || ifc.Flags&net.FlagLoopback != 0 {
			continue
		}
		addrs, _ := ifc.Addrs()
		for _, a := range addrs {
			n, ok := a.(*net.IPNet)
			if !ok || n.IP.To4() == nil {
				continue
			}
			ip, mask := n.IP.To4(), n.Mask
			if len(mask) == 16 {
				mask = mask[12:]
			}
			b := make(net.IP, 4)
			for i := range b {
				b[i] = ip[i] | ^mask[i]
			}
			out = append(out, b.String()+":"+port)
		}
	}
	return out
}

func Discover(targets []string, timeout time.Duration) []Endpoint {
	pc, err := net.ListenPacket("udp4", ":0")
	if err != nil {
		return nil
	}
	defer pc.Close()
	for _, t := range targets {
		if a, err := net.ResolveUDPAddr("udp4", t); err == nil {
			pc.WriteTo([]byte("APCHECK?"), a)
		}
	}
	pc.SetReadDeadline(time.Now().Add(timeout))
	seen := map[string]bool{}
	var out []Endpoint
	buf := make([]byte, 256)
	for {
		n, from, err := pc.ReadFrom(buf)
		if err != nil {
			return out
		}
		f := strings.SplitN(string(buf[:n]), " ", 4)
		if len(f) != 4 || f[0] != "APCHECK!" {
			continue
		}
		ip := from.(*net.UDPAddr).IP.String()
		addr := net.JoinHostPort(ip, f[1])
		if seen[addr] {
			continue
		}
		seen[addr] = true
		out = append(out, Endpoint{Name: f[3], Addr: addr, OnWifi: f[2] == "1"})
	}
}

// isLocalIP: an endpoint on this same PC would measure loopback, not the AP.
func isLocalIP(ip string) bool {
	p := net.ParseIP(ip)
	if p == nil {
		return false
	}
	if p.IsLoopback() {
		return true
	}
	addrs, _ := net.InterfaceAddrs()
	for _, a := range addrs {
		if n, ok := a.(*net.IPNet); ok && n.IP.Equal(p) {
			return true
		}
	}
	return false
}

// localIPFor: the source IP the OS would use to reach target (UDP connect sends nothing).
func localIPFor(target string) string {
	c, err := net.Dial("udp4", net.JoinHostPort(target, "9"))
	if err != nil {
		return ""
	}
	defer c.Close()
	return c.LocalAddr().(*net.UDPAddr).IP.String()
}

// viaWifi: does traffic to target leave through a Wi-Fi adapter? With a LAN cable plugged in,
// Windows prefers the cable and the "Wi-Fi" result would silently be a wired one.
// An empty wifiIPs list means "can't tell" and never blocks.
func viaWifi(target string, wifiIPs []string) bool {
	if len(wifiIPs) == 0 {
		return true
	}
	src := localIPFor(target)
	for _, ip := range wifiIPs {
		if ip == src {
			return true
		}
	}
	return src == ""
}
