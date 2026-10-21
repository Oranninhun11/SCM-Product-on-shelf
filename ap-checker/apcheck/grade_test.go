package main

import "testing"

func TestGradeThresholds(t *testing.T) {
	cases := []struct {
		name string
		got  Grade
		want Grade
	}{
		{"rssi strong", GradeRSSI(-55), Good},
		{"rssi edge good", GradeRSSI(-65), Good},
		{"rssi fair", GradeRSSI(-70), Fair},
		{"rssi weak", GradeRSSI(-80), Poor},
		{"latency good", GradeLatency(4), Good},
		{"latency fair", GradeLatency(25), Fair},
		{"latency poor", GradeLatency(80), Poor},
		{"loss none", GradeLoss(0), Good},
		{"loss 1 of 20 pings", GradeLoss(5), Fair},
		{"loss 2 of 20 pings", GradeLoss(10), Poor},
		{"speed good", GradeSpeed(250), Good},
		{"speed fair", GradeSpeed(50), Fair},
		{"speed poor", GradeSpeed(8), Poor},
	}
	for _, c := range cases {
		if c.got != c.want {
			t.Errorf("%s: got %v want %v", c.name, c.got, c.want)
		}
	}
}

func TestOverallIsWorstKnown(t *testing.T) {
	if g := Overall(Good, Unknown, Fair, Good); g != Fair {
		t.Fatalf("got %v want Fair", g)
	}
	if g := Overall(Unknown, Unknown); g != Unknown {
		t.Fatalf("all unknown: got %v want Unknown", g)
	}
	if g := Overall(Good, Poor, Fair); g != Poor {
		t.Fatalf("got %v want Poor", g)
	}
}
