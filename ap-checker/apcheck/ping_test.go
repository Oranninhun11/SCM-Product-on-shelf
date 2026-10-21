package main

import (
	"math"
	"testing"
)

func TestSummarizePings(t *testing.T) {
	// 10 sent, 2 lost (NaN), RTTs vary.
	nan := math.NaN()
	r := summarizePings([]float64{2, 4, nan, 2, 6, 2, nan, 4, 2, 2})
	if r.Sent != 10 || r.Received != 8 || r.LossPct != 20 {
		t.Fatalf("bad counts: %+v", r)
	}
	if r.AvgMs != 3 || r.MinMs != 2 || r.MaxMs != 6 {
		t.Fatalf("bad avg/min/max: %+v", r)
	}
	// jitter = mean |Δ| over consecutive received: 2,2,4,4,2,2,0 → 16/7
	if math.Abs(r.JitterMs-16.0/7) > 1e-9 {
		t.Fatalf("bad jitter: %v", r.JitterMs)
	}
}

func TestSummarizePingsAllLost(t *testing.T) {
	nan := math.NaN()
	r := summarizePings([]float64{nan, nan, nan})
	if r.LossPct != 100 || r.Received != 0 || r.AvgMs != 0 {
		t.Fatalf("bad all-lost: %+v", r)
	}
}
