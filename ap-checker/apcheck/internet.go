package main

// Internet fallback when no wired endpoint is found. Measures the ISP path, not the AP —
// the UI labels it that way. Uses Cloudflare's public speed-test endpoints.

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"sync"
	"sync/atomic"
	"time"
)

// Cloudflare 403s a single __down above ~50 MB (measured 20 Oct 2026), so streams loop 25 MB requests.
const CloudflareBase = "https://speed.cloudflare.com"

// Cloudflare answers 429 after many back-to-back runs (seen 20 Oct 2026 after ~10 runs).
var errRateLimited = errors.New("เซิร์ฟเวอร์ทดสอบ internet จำกัดจำนวนครั้ง — รอ 1–2 นาทีแล้วลองใหม่ (ถ้าใช้เครื่องปลายทางจะไม่ติดข้อจำกัดนี้)")

// countingReader is an endless upload body that stops at the deadline.
type countingReader struct {
	end   time.Time
	total *atomic.Int64
	left  int
}

func (r *countingReader) Read(p []byte) (int, error) {
	if r.left <= 0 || time.Now().After(r.end) {
		return 0, io.EOF
	}
	n := min(len(p), r.left)
	clear(p[:n])
	r.left -= n
	r.total.Add(int64(n))
	return n, nil
}

func MeasureInternet(ctx context.Context, base string, dir Direction, o SpeedOpts, progress func(float64)) (float64, error) {
	ctx, cancel := context.WithTimeout(ctx, o.Duration+10*time.Second)
	defer cancel()
	client := &http.Client{}
	end := time.Now().Add(o.Duration)
	var total atomic.Int64
	var good atomic.Int32
	var firstErr error
	var mu sync.Mutex
	fail := func(err error) {
		mu.Lock()
		if firstErr == nil {
			firstErr = err
		}
		mu.Unlock()
	}

	one := func() error {
		var req *http.Request
		var err error
		if dir == Download {
			req, err = http.NewRequestWithContext(ctx, "GET", base+"/__down?bytes=25000000", nil)
		} else {
			body := &countingReader{end: end, total: &total, left: 25 << 20}
			req, err = http.NewRequestWithContext(ctx, "POST", base+"/__up", body)
		}
		if err != nil {
			return err
		}
		resp, err := client.Do(req)
		if err != nil {
			return err
		}
		defer resp.Body.Close()
		if resp.StatusCode == http.StatusTooManyRequests {
			return errRateLimited
		}
		if resp.StatusCode != 200 {
			return fmt.Errorf("HTTP %d", resp.StatusCode)
		}
		if dir == Upload {
			io.Copy(io.Discard, resp.Body)
			return nil
		}
		buf := make([]byte, chunk)
		for time.Now().Before(end) {
			n, err := resp.Body.Read(buf)
			total.Add(int64(n))
			if err != nil {
				if errors.Is(err, io.EOF) {
					return nil
				}
				return err
			}
		}
		return nil
	}

	var wg sync.WaitGroup
	for range o.Streams {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for time.Now().Before(end) && ctx.Err() == nil {
				if err := one(); err != nil {
					fail(err)
					return
				}
				good.Add(1)
			}
		}()
	}

	done := make(chan struct{})
	go func() {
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

	time.Sleep(o.Warmup)
	warmBytes, warmT := total.Load(), time.Now()
	wg.Wait()
	close(done)
	if ctx.Err() != nil && good.Load() == 0 {
		return 0, ctx.Err()
	}
	if total.Load() == warmBytes {
		if errors.Is(firstErr, errRateLimited) {
			return 0, firstErr
		}
		if firstErr != nil {
			return 0, fmt.Errorf("ต่อ internet ไม่ได้: %w", firstErr)
		}
		return 0, errors.New("ต่อ internet ไม่ได้")
	}
	return float64(total.Load()-warmBytes) * 8 / time.Since(warmT).Seconds() / 1e6, nil
}
