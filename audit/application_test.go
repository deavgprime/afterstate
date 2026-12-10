package audit

import (
	"encoding/json"
	"fmt"
	"strings"
	"testing"
)

func applicationFixture(t testing.TB, expectation Expectation) (ApplicationEvidence, ApplicationExpected) {
	t.Helper()
	c := ApplicationContract{ApplicationVersion, Reset, DatabaseRecord, expectation}
	state := Absent
	if expectation == Retain {
		c.Operation, state = Resume, Matching
	}
	hash, err := c.Fingerprint()
	if err != nil {
		t.Fatal(err)
	}
	x := ApplicationExpected{strings.Repeat("1", 32), strings.Repeat("2", 32), hash, strings.Repeat("3", 32), strings.Repeat("4", 32)}
	e := ApplicationEvidence{Version: ApplicationVersion, Contract: c, Store: x.Store, Record: x.Record}
	for i, r := range []*ApplicationReceipt{&e.Prepared, &e.Transition, &e.Observed, &e.Cleanup} {
		*r = ApplicationReceipt{ApplicationBinding{x.Session, x.Attempt, x.Contract, x.Store, x.Record, i + 1, []string{"prepared", "transitioned", "observed", "cleaned"}[i]}, "complete", []ApplicationObservation{}}
	}
	e.Prepared.Observations = []ApplicationObservation{{"verified", Matching}}
	e.Observed.Observations = []ApplicationObservation{{"verified", state}}
	return e, x
}

func checkedApplication(t *testing.T, e ApplicationEvidence, want Status, code int) ApplicationReport {
	t.Helper()
	r, err := EvaluateApplication(e)
	if err != nil || r.Status != want || r.ExitCode != code || r.Validate() != nil {
		t.Fatalf("got %+v, %v; want %s/%d", r, err, want, code)
	}
	return r
}

func TestApplicationObservationTruthTables(t *testing.T) {
	states := []State{Matching, Changed, Absent, Replaced, Denied, Unavailable, Broken}
	for _, expectation := range []Expectation{Remove, Retain} {
		for _, preflight := range []bool{false, true} {
			verified := []Status{Fail, Fail, Pass, Inconclusive, Inconclusive, Unsupported, Error}
			uncertain := []Status{Inconclusive, Inconclusive, Inconclusive, Inconclusive, Inconclusive, Inconclusive, Error}
			unsupported := []Status{Unsupported, Unsupported, Unsupported, Unsupported, Unsupported, Unsupported, Error}
			if expectation == Retain {
				verified = []Status{Pass, Fail, Fail, Inconclusive, Inconclusive, Unsupported, Error}
			}
			if preflight {
				verified = []Status{Pass, Error, Error, Inconclusive, Inconclusive, Unsupported, Error}
				uncertain = []Status{Inconclusive, Error, Error, Inconclusive, Inconclusive, Inconclusive, Error}
				unsupported = []Status{Unsupported, Error, Error, Unsupported, Unsupported, Unsupported, Error}
			}
			for continuity, expected := range map[string][]Status{
				"verified": verified, "changed": uncertain, "unknown": uncertain, "denied": uncertain, "unsupported": unsupported,
				"error": {Error, Error, Error, Error, Error, Error, Error},
			} {
				for i, state := range states {
					t.Run(fmt.Sprintf("%s/%t/%s/%s", expectation, preflight, continuity, state), func(t *testing.T) {
						e, _ := applicationFixture(t, expectation)
						receipt := &e.Observed
						if preflight {
							receipt = &e.Prepared
						}
						receipt.Observations = []ApplicationObservation{{continuity, state}}
						code := map[Status]int{Pass: 0, Fail: 1, Error: 2, Inconclusive: 3, Unsupported: 3}[expected[i]]
						checkedApplication(t, e, expected[i], code)
					})
				}
			}
		}
	}
	for _, prepared := range []bool{false, true} {
		e, _ := applicationFixture(t, Remove)
		if prepared {
			e.Prepared.Observations = []ApplicationObservation{}
		} else {
			e.Observed.Observations = []ApplicationObservation{}
		}
		checkedApplication(t, e, Inconclusive, 3)
		e.Observed.Observations = []ApplicationObservation{{"error", Absent}}
		checkedApplication(t, e, Error, 2)
	}
}

func TestApplicationPhasePrecedence(t *testing.T) {
	states := []string{"complete", "unknown", "unsupported", "error"}
	for _, prepared := range states {
		for _, transitioned := range states {
			for _, observed := range states {
				for _, cleanup := range states {
					t.Run(strings.Join([]string{prepared, transitioned, observed, cleanup}, "/"), func(t *testing.T) {
						e, _ := applicationFixture(t, Remove)
						e.Prepared.Status, e.Transition.Status, e.Observed.Status, e.Cleanup.Status = prepared, transitioned, observed, cleanup
						want, code := Pass, 0
						if prepared == "unsupported" || transitioned == "unsupported" || observed == "unsupported" {
							want, code = Unsupported, 3
						}
						if prepared == "unknown" || transitioned == "unknown" || observed == "unknown" {
							want, code = Inconclusive, 3
						}
						if prepared == "error" || transitioned == "error" || observed == "error" {
							want, code = Error, 2
						}
						if cleanup != "complete" {
							code = 2
						}
						checkedApplication(t, e, want, code)
					})
				}
			}
		}
	}
	for _, before := range []State{Matching, Changed, Absent, Replaced, Denied, Unavailable, Broken} {
		e, _ := applicationFixture(t, Remove)
		e.Prepared.Observations[0].State, e.Observed.Observations[0].State = before, Broken
		checkedApplication(t, e, Error, 2)
	}
}

func TestApplicationBindingAndReplay(t *testing.T) {
	e, expected := applicationFixture(t, Remove)
	if _, err := EvaluateApplicationFor(e, expected); err != nil {
		t.Fatal(err)
	}
	for name, change := range map[string]func(*ApplicationExpected){
		"new attempt":      func(x *ApplicationExpected) { x.Attempt = strings.Repeat("a", 32) },
		"peer session":     func(x *ApplicationExpected) { x.Session = strings.Repeat("b", 32) },
		"other store":      func(x *ApplicationExpected) { x.Store = strings.Repeat("c", 32) },
		"other record":     func(x *ApplicationExpected) { x.Record = strings.Repeat("d", 32) },
		"other contract":   func(x *ApplicationExpected) { x.Contract = strings.Repeat("e", 64) },
		"invalid expected": func(x *ApplicationExpected) { x.Record = "private" },
	} {
		t.Run(name, func(t *testing.T) {
			x := expected
			change(&x)
			// A complete prior document is internally valid, but cannot satisfy a new ledger entry.
			if e.Validate() != nil || e.ValidateFor(x) == nil {
				t.Fatal("whole document substitution was accepted")
			}
			if _, err := EvaluateApplicationFor(e, x); err == nil {
				t.Fatal("bound evaluator accepted substitution")
			}
		})
	}
	for name, change := range map[string]func(*ApplicationEvidence){
		"version":          func(e *ApplicationEvidence) { e.Version = Version },
		"contract version": func(e *ApplicationEvidence) { e.Contract.Version = Version },
		"probe":            func(e *ApplicationEvidence) { e.Contract.Probe = "private" },
		"operation":        func(e *ApplicationEvidence) { e.Contract.Operation = Recreate },
		"expectation":      func(e *ApplicationEvidence) { e.Contract.Expectation = Retain },
		"store":            func(e *ApplicationEvidence) { e.Store = strings.Repeat("a", 32) },
		"record":           func(e *ApplicationEvidence) { e.Record = strings.Repeat("a", 32) },
		"session":          func(e *ApplicationEvidence) { e.Observed.Binding.Session = strings.Repeat("a", 32) },
		"attempt":          func(e *ApplicationEvidence) { e.Observed.Binding.Attempt = strings.Repeat("a", 32) },
		"binding store":    func(e *ApplicationEvidence) { e.Observed.Binding.Store = strings.Repeat("a", 32) },
		"binding record":   func(e *ApplicationEvidence) { e.Observed.Binding.Record = strings.Repeat("a", 32) },
		"fingerprint":      func(e *ApplicationEvidence) { e.Observed.Binding.Contract = strings.Repeat("a", 64) },
		"phase":            func(e *ApplicationEvidence) { e.Observed.Binding.Phase = "prepared" },
		"sequence":         func(e *ApplicationEvidence) { e.Observed.Binding.Sequence = 1 },
		"status":           func(e *ApplicationEvidence) { e.Observed.Status = "private" },
		"continuity":       func(e *ApplicationEvidence) { e.Observed.Observations[0].Continuity = "private" },
		"state":            func(e *ApplicationEvidence) { e.Observed.Observations[0].State = "private" },
		"nil observations": func(e *ApplicationEvidence) { e.Observed.Observations = nil },
		"duplicates": func(e *ApplicationEvidence) {
			e.Observed.Observations = append(e.Observed.Observations, e.Observed.Observations[0])
		},
		"transition observations": func(e *ApplicationEvidence) { e.Transition.Observations = e.Observed.Observations },
		"cleanup observations":    func(e *ApplicationEvidence) { e.Cleanup.Observations = e.Observed.Observations },
	} {
		t.Run(name, func(t *testing.T) {
			bad, _ := applicationFixture(t, Remove)
			change(&bad)
			if _, err := EvaluateApplication(bad); err == nil {
				t.Fatal("invalid application evidence accepted")
			}
		})
	}
}

func TestApplicationStrictJSON(t *testing.T) {
	e, expected := applicationFixture(t, Remove)
	b, _ := json.Marshal(e)
	valid := string(b)
	if decoded, err := DecodeApplicationEvidence(strings.NewReader(valid)); err != nil || decoded.ValidateFor(expected) != nil {
		t.Fatal("valid evidence rejected", err)
	}
	for name, text := range map[string]string{
		"unknown":            strings.Replace(valid, "{", `{"private":"value",`, 1),
		"duplicate":          strings.Replace(valid, "{", `{"version":"afterstate/application/v1",`, 1),
		"trailing":           valid + "{}",
		"null":               strings.Replace(valid, `"observations":[]`, `"observations":null`, 1),
		"missing":            strings.Replace(valid, `"record":"`+e.Record+`",`, "", 1),
		"uppercase key":      strings.Replace(valid, `"store":`, `"Store":`, 1),
		"uppercase identity": strings.ReplaceAll(valid, e.Store, strings.Repeat("A", 32)),
		"bad identity":       strings.ReplaceAll(valid, e.Store, strings.Repeat("x", 32)),
		"malformed unicode":  strings.Replace(valid, `"complete"`, `"\ud800"`, 1),
		"invalid utf8":       valid + string([]byte{0xff}),
		"oversized":          strings.Repeat(" ", MaxDocumentBytes) + valid,
	} {
		t.Run(name, func(t *testing.T) {
			if _, err := DecodeApplicationEvidence(strings.NewReader(text)); err == nil {
				t.Fatal("ambiguous document accepted")
			}
		})
	}
}

func TestApplicationReportClosedProjection(t *testing.T) {
	e, expected := applicationFixture(t, Remove)
	r := checkedApplication(t, e, Pass, 0)
	b, _ := json.Marshal(r)
	for _, private := range []string{expected.Session, expected.Attempt, expected.Contract, expected.Store, expected.Record} {
		if strings.Contains(string(b), private) {
			t.Fatal("private identity in report")
		}
	}
	for name, change := range map[string]func(*ApplicationReport){
		"version":          func(r *ApplicationReport) { r.Version = Version },
		"tool version":     func(r *ApplicationReport) { r.ToolVersion = "private" },
		"evidence":         func(r *ApplicationReport) { r.Evidence = "authenticated" },
		"probe":            func(r *ApplicationReport) { r.Probe = "private" },
		"status":           func(r *ApplicationReport) { r.Status = NotApplicable },
		"reason":           func(r *ApplicationReport) { r.Reason = "private" },
		"OS removal":       func(r *ApplicationReport) { r.Reason = "owned_object_absent" },
		"wrong predicate":  func(r *ApplicationReport) { r.Reason = "owned_marker_retained" },
		"wrong status":     func(r *ApplicationReport) { r.Reason = "store_identity_uncertain" },
		"counts":           func(r *ApplicationReport) { r.Counts.Pass = 2 },
		"execution":        func(r *ApplicationReport) { r.Execution = "private" },
		"exit":             func(r *ApplicationReport) { r.ExitCode = 2 },
		"incomplete pass":  func(r *ApplicationReport) { r.Execution, r.ExitCode = "incomplete", 3 },
		"false error code": func(r *ApplicationReport) { r.Execution, r.ExitCode = "error", 0 },
	} {
		t.Run(name, func(t *testing.T) {
			bad := r
			change(&bad)
			if bad.Validate() == nil {
				t.Fatal("invalid report accepted")
			}
		})
	}
}
