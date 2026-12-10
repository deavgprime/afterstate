package audit

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"reflect"
	"strings"
	"testing"
)

func TestCloneReports(t *testing.T) {
	for _, scenario := range []string{"pass", "fail", "incomplete", "error"} {
		e := cloneFixture()
		switch scenario {
		case "fail":
			e.Continuations[1].Blocks = append([]Block(nil), e.Continuations[0].Blocks...)
		case "incomplete":
			e.Dump = "unknown"
		case "error":
			e.Cleanup = "error"
		}
		r, err := EvaluateClone(e)
		if err != nil {
			t.Fatal(err)
		}
		for _, write := range []func(io.Writer, CloneReport) error{WriteCloneJSON, WriteCloneJUnit, WriteCloneSARIF} {
			var b bytes.Buffer
			if err := write(&b, r); err != nil || b.Len() == 0 {
				t.Fatal("clone report failed")
			}
			invalid := r
			invalid.Reason = "private-value"
			if err := write(io.Discard, invalid); err == nil {
				t.Fatal("invalid clone report accepted")
			}
		}
		b, err := json.Marshal(e)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := DecodeCloneEvidence(bytes.NewReader(b)); err != nil {
			t.Fatal(err)
		}
	}
}

func FuzzCloneEvidence(f *testing.F) {
	b, err := json.Marshal(cloneFixture())
	if err != nil {
		f.Fatal(err)
	}
	f.Add(b)
	f.Add([]byte(`{}`))
	f.Fuzz(func(t *testing.T, b []byte) {
		e, err := DecodeCloneEvidence(bytes.NewReader(b))
		if err != nil {
			return
		}
		r, err := EvaluateClone(e)
		if err != nil || r.Validate() != nil {
			t.Fatal("validated clone evidence produced invalid report")
		}
	})
}

func cloneFixture() CloneEvidence {
	e := CloneEvidence{Version: Version, Boundary: "process", Consumer: "guest", Source: "python_random", Expectation: Distinct, Snapshot: strings.Repeat("a", 64), WarmState: strings.Repeat("b", 64), Dump: "complete", Cleanup: "complete", BlockBytes: 32, Continuations: []Continuation{}}
	for i := 0; i < 4; i++ {
		c := Continuation{Instance: fmt.Sprintf("%032x", i+1), Process: fmt.Sprintf("%032x", i+10), Token: fmt.Sprintf("%032x", i+20), Snapshot: e.Snapshot, WarmState: e.WarmState, Restore: "complete", Blocks: []Block{}}
		for j := 0; j < 32; j++ {
			h := sha256.Sum256([]byte(fmt.Sprintf("%d:%d", i, j)))
			c.Blocks = append(c.Blocks, Block{j, fmt.Sprintf("%x", h)})
		}
		e.Continuations = append(e.Continuations, c)
	}
	return e
}
func TestCloneControls(t *testing.T) {
	e := cloneFixture()
	r, err := EvaluateClone(e)
	if err != nil || r.Status != Pass || r.EqualPairs != 0 || r.AlignedPairs != 192 {
		t.Fatal("fresh control failed")
	}
	e.Continuations[0], e.Continuations[3] = e.Continuations[3], e.Continuations[0]
	s, err := EvaluateClone(e)
	if err != nil || !reflect.DeepEqual(r, s) {
		t.Fatal("ordering changed result")
	}
	for i := range e.Continuations {
		e.Continuations[i].Blocks = append([]Block(nil), e.Continuations[0].Blocks...)
	}
	r, err = EvaluateClone(e)
	if err != nil || r.Status != Fail || r.EqualPairs != 192 {
		t.Fatal("copied blocks not detected")
	}
	e.Expectation = Replay
	r, err = EvaluateClone(e)
	if err != nil || r.Status != Pass {
		t.Fatal("explicit replay failed")
	}
	e = cloneFixture()
	e.Expectation = Replay
	r, err = EvaluateClone(e)
	if err != nil || r.Status != Fail {
		t.Fatal("different replay accepted")
	}
}
func TestCloneInvalidProvenance(t *testing.T) {
	mutations := []func(*CloneEvidence){func(e *CloneEvidence) { e.Continuations = e.Continuations[:3] }, func(e *CloneEvidence) { e.Continuations[1].Process = e.Continuations[0].Process }, func(e *CloneEvidence) { e.Continuations[1].Instance = e.Continuations[0].Instance }, func(e *CloneEvidence) { e.Continuations[1].Token = e.Continuations[0].Token }, func(e *CloneEvidence) { e.Continuations[0].Snapshot = strings.Repeat("f", 64) }, func(e *CloneEvidence) { e.Continuations[0].WarmState = "" }, func(e *CloneEvidence) { e.Continuations[0].Blocks = e.Continuations[0].Blocks[:31] }, func(e *CloneEvidence) { e.Continuations[0].Blocks[0].Index = 1 }, func(e *CloneEvidence) { e.BlockBytes = 0 }, func(e *CloneEvidence) { e.Boundary = "vm" }, func(e *CloneEvidence) { e.Consumer = "remote_model" }}
	for i, mutate := range mutations {
		e := cloneFixture()
		mutate(&e)
		if _, err := EvaluateClone(e); err == nil {
			t.Fatalf("invalid experiment %d accepted", i)
		}
	}
	for _, state := range []string{"error", "unknown", "unsupported"} {
		e := cloneFixture()
		e.Continuations[0].Restore = state
		r, err := EvaluateClone(e)
		if err != nil || r.ExitCode == 0 {
			t.Fatal("unverified restore passed")
		}
	}
	e := cloneFixture()
	e.Cleanup = "error"
	r, err := EvaluateClone(e)
	if err != nil || r.ExitCode != 2 {
		t.Fatal("failed cleanup passed")
	}
}
func TestShiftedOverlapLimit(t *testing.T) {
	e := cloneFixture()
	for i := 1; i < 4; i++ {
		for j := 0; j < 32; j++ {
			e.Continuations[i].Blocks[j].Digest = e.Continuations[0].Blocks[(j+i)%32].Digest
		}
	}
	r, err := EvaluateClone(e)
	if err != nil || r.EqualPairs != 0 || r.Reason != "no_aligned_repetition_observed" {
		t.Fatal("aligned-only detector scope changed")
	}
}
