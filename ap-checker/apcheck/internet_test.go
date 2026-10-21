package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
	"time"
)

func fakeCloudflare(t *testing.T) string {
	mux := http.NewServeMux()
	mux.HandleFunc("/__down", func(w http.ResponseWriter, r *http.Request) {
		n, _ := strconv.Atoi(r.URL.Query().Get("bytes"))
		buf := make([]byte, 64<<10)
		for n > 0 {
			k := min(n, len(buf))
			if _, err := w.Write(buf[:k]); err != nil {
				return
			}
			n -= k
		}
	})
	mux.HandleFunc("/__up", func(w http.ResponseWriter, r *http.Request) {
		io.Copy(io.Discard, r.Body)
	})
	s := httptest.NewServer(mux)
	t.Cleanup(s.Close)
	return s.URL
}

func TestInternetSpeedAgainstFake(t *testing.T) {
	base := fakeCloudflare(t)
	opt := SpeedOpts{Streams: 2, Duration: 1200 * time.Millisecond, Warmup: 200 * time.Millisecond}
	for _, dir := range []Direction{Download, Upload} {
		mbps, err := MeasureInternet(context.Background(), base, dir, opt, nil)
		if err != nil {
			t.Fatalf("dir %d: %v", dir, err)
		}
		if mbps < 50 {
			t.Fatalf("dir %d: implausible %.0f Mbps on loopback", dir, mbps)
		}
	}
}

func TestInternetUnreachable(t *testing.T) {
	opt := SpeedOpts{Streams: 1, Duration: 500 * time.Millisecond, Warmup: 100 * time.Millisecond}
	if _, err := MeasureInternet(context.Background(), "http://127.0.0.1:1", Download, opt, nil); err == nil {
		t.Fatal("unreachable host must error")
	}
}

func TestInternetRateLimitedHasPlainMessage(t *testing.T) {
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(429) }))
	t.Cleanup(s.Close)
	opt := SpeedOpts{Streams: 2, Duration: 500 * time.Millisecond, Warmup: 100 * time.Millisecond}
	_, err := MeasureInternet(context.Background(), s.URL, Download, opt, nil)
	if err != errRateLimited {
		t.Fatalf("want errRateLimited, got %v", err)
	}
}
