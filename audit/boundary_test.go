package audit

import (
	"bytes"
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

func boundaryFixture(t *testing.T, state State) (BoundaryEvidence, BoundaryExpectation) {
	t.Helper()
	e := fixture(t, Remove, state)
	b := BoundaryEvidence{BoundaryVersion, e.Contract, e.Source, e.Destination, e.Prepared, e.Transition, e.Observed}
	expected := BoundaryExpectation{e.Prepared.Binding.Session, e.Prepared.Binding.Attempt, e.Prepared.Binding.Contract, e.Source, e.Destination}
	return b, expected
}

func TestBoundaryTruthTable(t *testing.T) {
	for _, tc := range []struct {
		state    State
		decision string
	}{{Absent, "verified"}, {Matching, "failed"}, {Changed, "failed"}, {Denied, "unknown"}, {Replaced, "unknown"}, {Unavailable, "unknown"}, {Broken, "unknown"}, {"", "unknown"}} {
		t.Run(string(tc.state), func(t *testing.T) {
			e, expected := boundaryFixture(t, tc.state)
			r, err := EvaluateBoundary(e, expected)
			if err != nil || r.Decision != tc.decision {
				t.Fatalf("unexpected boundary: %+v %v", r, err)
			}
			final, err := Evaluate(fixture(t, Remove, tc.state))
			if err != nil || !reflect.DeepEqual(final.Findings, r.Findings) || final.Counts != r.Counts {
				t.Fatal("classification diverged")
			}
		})
	}
}

func TestBoundaryRejectsEvidenceSubstitution(t *testing.T) {
	for _, field := range []string{"session", "attempt", "contract", "source", "destination"} {
		t.Run(field, func(t *testing.T) {
			e, expected := boundaryFixture(t, Absent)
			switch field {
			case "session":
				expected.Session = strings.Repeat("a", 32)
			case "attempt":
				expected.Attempt = strings.Repeat("a", 32)
			case "contract":
				expected.Contract = strings.Repeat("a", 64)
			case "source":
				expected.Source = strings.Repeat("a", 32)
			case "destination":
				expected.Destination = strings.Repeat("a", 32)
			}
			if _, err := EvaluateBoundary(e, expected); err == nil {
				t.Fatal("substitution accepted")
			}
		})
	}
}

func TestBoundaryIncompleteReceiptsHold(t *testing.T) {
	for _, status := range []string{"error", "unknown", "unsupported"} {
		for index := range 3 {
			e, expected := boundaryFixture(t, Absent)
			receipts := []*Receipt{&e.Prepared, &e.Transition, &e.Observed}
			receipts[index].Status = status
			r, err := EvaluateBoundary(e, expected)
			if err != nil || r.Decision != "unknown" {
				t.Fatalf("incomplete admitted: %+v %v", r, err)
			}
		}
	}
}

func TestBoundaryPolicyAndGeneration(t *testing.T) {
	for _, mutate := range []func(*BoundaryEvidence){
		func(e *BoundaryEvidence) { e.Version = Version },
		func(e *BoundaryEvidence) { e.Contract.Operation = Resume },
		func(e *BoundaryEvidence) { e.Contract.Rules[0].Expectation = Retain },
		func(e *BoundaryEvidence) { e.Contract.Rules[0].Expectation = Observe },
		func(e *BoundaryEvidence) { e.Contract.Rules = nil },
		func(e *BoundaryEvidence) { e.Observed.Binding.Attempt = strings.Repeat("a", 32) },
		func(e *BoundaryEvidence) { e.Destination = strings.Repeat("a", 32) },
	} {
		e, expected := boundaryFixture(t, Absent)
		mutate(&e)
		if _, err := EvaluateBoundary(e, expected); err == nil {
			t.Fatal("invalid boundary accepted")
		}
	}
	e, expected := boundaryFixture(t, Absent)
	e.Contract.Operation = Recreate
	digest, err := e.Contract.Fingerprint()
	if err != nil {
		t.Fatal(err)
	}
	e.Destination = strings.Repeat("a", 32)
	expected.Destination = e.Destination
	expected.Contract = digest
	for _, receipt := range []*Receipt{&e.Prepared, &e.Transition, &e.Observed} {
		receipt.Binding.Contract = digest
	}
	e.Transition.Binding.Generation = e.Destination
	e.Observed.Binding.Generation = e.Destination
	r, err := EvaluateBoundary(e, expected)
	if err != nil || r.Decision != "verified" {
		t.Fatalf("recreation rejected: %+v %v", r, err)
	}
}

func TestBoundaryDoesNotImplyFinalCleanup(t *testing.T) {
	e, expected := boundaryFixture(t, Absent)
	r, err := EvaluateBoundary(e, expected)
	if err != nil || r.Decision != "verified" {
		t.Fatal("boundary failed")
	}
	f := fixture(t, Remove, Absent)
	f.Cleanup.Status = "unknown"
	final, err := Evaluate(f)
	if err != nil || final.ExitCode != 2 {
		t.Fatal("final cleanup requirement lost")
	}
	raw, err := json.Marshal(e)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := DecodeBoundaryEvidence(bytes.NewReader(raw)); err != nil {
		t.Fatal(err)
	}
	for _, invalid := range []string{
		strings.Replace(string(raw), `"version":`, `"version":"duplicate","version":`, 1),
		strings.TrimSuffix(string(raw), "}") + `,"cleanup":{}}`,
		strings.Replace(string(raw), `"observed":`, `"observed":null,"unused":`, 1),
	} {
		if _, err := DecodeBoundaryEvidence(strings.NewReader(invalid)); err == nil {
			t.Fatal("ambiguous document accepted")
		}
	}
	output, err := json.Marshal(r)
	if err != nil {
		t.Fatal(err)
	}
	for _, private := range []string{expected.Session, expected.Attempt, expected.Source, expected.Contract, "cleanup", "usable"} {
		if strings.Contains(string(output), private) {
			t.Fatal("boundary report contains private or final-only field")
		}
	}
}
