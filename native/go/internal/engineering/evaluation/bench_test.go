package evaluation

import (
	"context"
	"fmt"
	"os"
	"testing"
)

// BenchmarkWorkflows runs complete workflows, with one and with two of them for each processor. Most of the time is Node, which runs the
// code of the synthetic repositories.
func BenchmarkWorkflows(b *testing.B) {
	for _, n := range []int{72, 100} {
		for _, workers := range []int{4, 8} {
			b.Run(fmt.Sprintf("%d/workers=%d", n, workers), func(b *testing.B) {
				h, err := NewHost(context.Background(), os.Getenv, workers)
				if err != nil {
					b.Skip("no Node program on this machine")
				}
				list := Scenarios()
				list = append(list, list...)[:n]
				for b.Loop() {
					r, _, err := Evaluate(b.Context(), list, Options{Host: h, Strict: true, Workers: workers})
					if err != nil || !r.Good() {
						b.Fatal(err, r.Wrong)
					}
					b.ReportMetric(r.Latency.P50, "p50-ms")
					b.ReportMetric(r.Latency.P95, "p95-ms")
					b.ReportMetric(float64(n)/r.WallMS*1000, "workflows/s")
					b.ReportMetric(r.PeakRSS, "peak-MB")
				}
			})
		}
	}
}
