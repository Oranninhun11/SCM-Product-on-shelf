package main

import (
	"context"
	"math"
	"time"
)

type PingResult struct {
	Target   string  `json:"target"`
	Sent     int     `json:"sent"`
	Received int     `json:"received"`
	LossPct  float64 `json:"loss_pct"`
	AvgMs    float64 `json:"avg_ms"`
	MinMs    float64 `json:"min_ms"`
	MaxMs    float64 `json:"max_ms"`
	JitterMs float64 `json:"jitter_ms"`
}

// summarizePings: NaN marks a lost probe. Jitter = mean |Δ| between consecutive replies (RFC 3550 style, unsmoothed).
func summarizePings(rtts []float64) PingResult {
	r := PingResult{Sent: len(rtts), MinMs: math.Inf(1)}
	var sum, jsum float64
	prev := math.NaN()
	for _, v := range rtts {
		if math.IsNaN(v) {
			continue
		}
		r.Received++
		sum += v
		r.MinMs = math.Min(r.MinMs, v)
		r.MaxMs = math.Max(r.MaxMs, v)
		if !math.IsNaN(prev) {
			jsum += math.Abs(v - prev)
		}
		prev = v
	}
	if r.Sent > 0 {
		r.LossPct = float64(r.Sent-r.Received) * 100 / float64(r.Sent)
	}
	if r.Received == 0 {
		r.MinMs = 0
		return r
	}
	r.AvgMs = sum / float64(r.Received)
	if r.Received > 1 {
		r.JitterMs = jsum / float64(r.Received-1)
	}
	return r
}

// PingSeries probes target count times, interval apart. pingOnce is per-OS.
func PingSeries(ctx context.Context, target string, count int, interval time.Duration, each func(i int, ms float64)) PingResult {
	rtts := make([]float64, 0, count)
	for i := range count {
		if ctx.Err() != nil {
			break
		}
		t0 := time.Now()
		ms := pingOnce(target, time.Second)
		rtts = append(rtts, ms)
		if each != nil {
			each(i, ms)
		}
		if d := interval - time.Since(t0); d > 0 {
			select {
			case <-ctx.Done():
			case <-time.After(d):
			}
		}
	}
	r := summarizePings(rtts)
	r.Target = target
	return r
}
