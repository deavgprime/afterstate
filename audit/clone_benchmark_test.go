package audit

import (
	"testing"
)

func BenchmarkEvaluateClone(b *testing.B) {
	e := cloneFixture()
	b.ReportAllocs()
	for b.Loop() {
		if _, err := EvaluateClone(e); err != nil {
			b.Fatal(err)
		}
	}
}
