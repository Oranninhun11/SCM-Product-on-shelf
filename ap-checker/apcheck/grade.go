package main

// Grade is the customer-facing verdict: ดี / พอใช้ / ควรแก้.
type Grade int

const (
	Unknown Grade = -1
	Good    Grade = 0
	Fair    Grade = 1
	Poor    Grade = 2
)

func (g Grade) String() string {
	if g < Good || g > Poor {
		return "unknown"
	}
	return [...]string{"good", "fair", "poor"}[g]
}

func (g Grade) MarshalText() ([]byte, error) { return []byte(g.String()), nil }

func band(v, good, fair float64, higherIsBetter bool) Grade {
	if !higherIsBetter {
		v, good, fair = -v, -good, -fair
	}
	switch {
	case v >= good:
		return Good
	case v >= fair:
		return Fair
	}
	return Poor
}

// Thresholds are for an office client, not a POC criterion — POC scoring stays in ap-checker.
func GradeRSSI(dbm int) Grade       { return band(float64(dbm), -65, -72, true) }
func GradeLatency(ms float64) Grade { return band(ms, 10, 30, false) }
func GradeLoss(pct float64) Grade   { return band(pct, 0.5, 5, false) } // 20 pings: 1 lost = Fair, 2+ = Poor
func GradeSpeed(mbps float64) Grade { return band(mbps, 100, 30, true) }

// Overall is the worst known grade; Unknown entries are skipped.
func Overall(gs ...Grade) Grade {
	worst := Unknown
	for _, g := range gs {
		if g > worst {
			worst = g
		}
	}
	return worst
}
