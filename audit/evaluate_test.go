package audit

import (
	"bytes"
	"encoding/json"
	"encoding/xml"
	"fmt"
	"io"
	"reflect"
	"strings"
	"testing"
)

func fixture(t testing.TB, expectation Expectation, state State) Evidence {
	t.Helper()
	c := Contract{Version, Reset, []Rule{{"tmp_visible", expectation}}}
	if expectation == Observe {
		c.Rules = append(c.Rules, Rule{"tmp_hidden", Remove})
	}
	fingerprint, err := c.Fingerprint()
	if err != nil {
		t.Fatal(err)
	}
	e := Evidence{Version: Version, Contract: c, Source: strings.Repeat("1", 32), Destination: strings.Repeat("1", 32)}
	for i, p := range []*Receipt{&e.Prepared, &e.Transition, &e.Observed, &e.Cleanup} {
		*p = Receipt{Binding: Binding{strings.Repeat("2", 32), strings.Repeat("3", 32), fingerprint, e.Source, i + 1, []string{"prepared", "transitioned", "observed", "cleaned"}[i]}, Status: "complete", Observations: []Observation{}}
	}
	e.Prepared.Observations = []Observation{{"tmp_visible", Matching}}
	if state != "" {
		e.Observed.Observations = []Observation{{"tmp_visible", state}}
	}
	if expectation == Observe {
		e.Prepared.Observations = append(e.Prepared.Observations, Observation{"tmp_hidden", Matching})
		e.Observed.Observations = append(e.Observed.Observations, Observation{"tmp_hidden", Absent})
	}
	return e
}

func TestTruthTable(t *testing.T) {
	states := []State{Matching, Changed, Absent, Replaced, Denied, Unavailable, Broken, ""}
	want := map[Expectation][]Status{
		Remove:  {Fail, Fail, Pass, Inconclusive, Inconclusive, Unsupported, Error, Inconclusive},
		Retain:  {Pass, Fail, Fail, Inconclusive, Inconclusive, Unsupported, Error, Inconclusive},
		Observe: {NotApplicable, NotApplicable, NotApplicable, Inconclusive, Inconclusive, Unsupported, Error, Inconclusive},
	}
	for expectation, expected := range want {
		for i, state := range states {
			t.Run(string(expectation)+"/"+string(state), func(t *testing.T) {
				r, err := Evaluate(fixture(t, expectation, state))
				if err != nil {
					t.Fatal(err)
				}
				for _, f := range r.Findings {
					if f.Probe == "tmp_visible" && f.Status != expected[i] {
						t.Fatalf("got %s want %s", f.Status, expected[i])
					}
				}
				if err := r.Validate(); err != nil {
					t.Fatal(err)
				}
			})
		}
	}
}

func TestInvalidEvidence(t *testing.T) {
	cases := map[string]func(*Evidence){
		"empty rules":      func(e *Evidence) { e.Contract.Rules = nil },
		"unknown probe":    func(e *Evidence) { e.Contract.Rules[0].Probe = "private-label" },
		"wrong version":    func(e *Evidence) { e.Version = "future" },
		"wrong contract":   func(e *Evidence) { e.Observed.Binding.Contract = strings.Repeat("a", 64) },
		"stale attempt":    func(e *Evidence) { e.Observed.Binding.Attempt = strings.Repeat("4", 32) },
		"wrong phase":      func(e *Evidence) { e.Observed.Binding.Phase = "prepared" },
		"wrong order":      func(e *Evidence) { e.Observed.Binding.Sequence = 2 },
		"wrong generation": func(e *Evidence) { e.Observed.Binding.Generation = strings.Repeat("5", 32) },
		"duplicate observations": func(e *Evidence) {
			e.Observed.Observations = append(e.Observed.Observations, e.Observed.Observations[0])
		},
		"invalid state":     func(e *Evidence) { e.Observed.Observations[0].State = "clean" },
		"transition data":   func(e *Evidence) { e.Transition.Observations = e.Observed.Observations },
		"invalid receipt":   func(e *Evidence) { e.Transition.Status = "accepted" },
		"null observations": func(e *Evidence) { e.Observed.Observations = nil },
		"wrong destination": func(e *Evidence) { e.Destination = strings.Repeat("6", 32) },
	}
	for name, mutate := range cases {
		t.Run(name, func(t *testing.T) {
			e := fixture(t, Remove, Absent)
			mutate(&e)
			if _, err := Evaluate(e); err == nil {
				t.Fatal("invalid evidence accepted")
			}
		})
	}
}

func TestIncompleteCannotPass(t *testing.T) {
	for _, phase := range []string{"prepared", "transition", "observed", "cleanup"} {
		for _, state := range []string{"error", "unsupported", "unknown"} {
			t.Run(phase+"/"+state, func(t *testing.T) {
				e := fixture(t, Remove, Absent)
				switch phase {
				case "prepared":
					e.Prepared.Status = state
				case "transition":
					e.Transition.Status = state
				case "observed":
					e.Observed.Status = state
				case "cleanup":
					e.Cleanup.Status = state
				}
				r, err := Evaluate(e)
				if err != nil {
					t.Fatal(err)
				}
				if r.ExitCode == 0 {
					t.Fatal("incomplete run passed")
				}
				if err := r.Validate(); err != nil {
					t.Fatal(err)
				}
			})
		}
	}
	for _, s := range []State{Changed, Absent, Replaced, Denied, Unavailable, Broken, ""} {
		e := fixture(t, Remove, Absent)
		e.Prepared.Observations = []Observation{}
		if s != "" {
			e.Prepared.Observations = append(e.Prepared.Observations, Observation{"tmp_visible", s})
		}
		r, err := Evaluate(e)
		if err != nil || r.ExitCode == 0 {
			t.Fatal("invalid preparation passed")
		}
	}
}

func TestOrderAndIdentityInvariance(t *testing.T) {
	e := fixture(t, Observe, Absent)
	r, err := Evaluate(e)
	if err != nil {
		t.Fatal(err)
	}
	e.Contract.Rules[0], e.Contract.Rules[1] = e.Contract.Rules[1], e.Contract.Rules[0]
	e.Prepared.Observations[0], e.Prepared.Observations[1] = e.Prepared.Observations[1], e.Prepared.Observations[0]
	for _, p := range []*Receipt{&e.Prepared, &e.Transition, &e.Observed, &e.Cleanup} {
		p.Binding.Session = strings.Repeat("a", 32)
		p.Binding.Attempt = strings.Repeat("b", 32)
	}
	s, err := Evaluate(e)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(r, s) {
		t.Fatal("order or private identity changed verdict")
	}
	e.Observed.Observations = []Observation{}
	s, err = Evaluate(e)
	if err != nil {
		t.Fatal(err)
	}
	if s.ExitCode == 0 {
		t.Fatal("removing evidence improved verdict")
	}
}

func TestReports(t *testing.T) {
	for _, state := range []State{Matching, Absent, Unavailable, Broken} {
		r, err := Evaluate(fixture(t, Remove, state))
		if err != nil {
			t.Fatal(err)
		}
		var b bytes.Buffer
		if err := WriteJSON(&b, r); err != nil {
			t.Fatal(err)
		}
		if !json.Valid(b.Bytes()) {
			t.Fatal("invalid JSON")
		}
		b.Reset()
		if err := WriteJUnit(&b, r); err != nil {
			t.Fatal(err)
		}
		var s junitSuite
		if err := xml.Unmarshal(b.Bytes(), &s); err != nil {
			t.Fatal(err)
		}
		if r.ExitCode == 3 && s.Errors == 0 {
			t.Fatal("incomplete JUnit has no execution error")
		}
		b.Reset()
		if err := WriteSARIF(&b, r); err != nil {
			t.Fatal(err)
		}
		if !json.Valid(b.Bytes()) {
			t.Fatal("invalid SARIF")
		}
		if strings.Contains(b.String(), strings.Repeat("2", 32)) {
			t.Fatal("private identity leaked")
		}
	}
	r, _ := Evaluate(fixture(t, Remove, Absent))
	r.Findings[0].Reason = "benign-confidential-value"
	for _, write := range []func(io.Writer, Report) error{WriteJSON, WriteJUnit, WriteSARIF} {
		if err := write(io.Discard, r); err == nil {
			t.Fatal("untrusted report text accepted")
		}
	}
}

func TestStrictDecoder(t *testing.T) {
	e := fixture(t, Remove, Absent)
	b, err := json.Marshal(e)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := DecodeEvidence(bytes.NewReader(b)); err != nil {
		t.Fatal(err)
	}
	invalid := []string{`null`, `[]`, `{}`, string(b) + ` {}`, strings.Replace(string(b), `"version":`, `"version":"afterstate/v1","version":`, 1), strings.Replace(string(b), `"version"`, `"Version"`, 1), strings.Replace(string(b), `"sequence":1`, `"sequence":null`, 1), strings.Replace(string(b), `"sequence":1`, `"sequence":1073741825`, 1), strings.Replace(string(b), `"sequence":1`, `"sequence":1.0`, 1), strings.Replace(string(b), `"session":"`, `"session":"\ud800`, 1), strings.Replace(string(b), `"session":"`, "\"session\":\"\xff", 1), strings.Replace(string(b), `"version":`, `"v\u0065rsion":"afterstate/v1","version":`, 1)}
	for i, s := range invalid {
		t.Run(fmt.Sprint(i), func(t *testing.T) {
			if _, err := DecodeEvidence(strings.NewReader(s)); err == nil {
				t.Fatal("ambiguous input accepted")
			}
		})
	}
	if _, err := DecodeEvidence(strings.NewReader(strings.Repeat(" ", MaxDocumentBytes+1))); err == nil {
		t.Fatal("oversize accepted")
	}
	if err := DecodeStrict(strings.NewReader(`{}`), nil); err == nil {
		t.Fatal("nil target accepted")
	}
}

func FuzzDecodeEvidence(f *testing.F) {
	b, err := json.Marshal(fixture(f, Remove, Absent))
	if err != nil {
		f.Fatal(err)
	}
	f.Add(b)
	f.Add([]byte(`{"version":null}`))
	f.Fuzz(func(t *testing.T, b []byte) {
		e, err := DecodeEvidence(bytes.NewReader(b))
		if err != nil {
			return
		}
		r, err := Evaluate(e)
		if err != nil {
			t.Fatal("decoder accepted invalid evidence")
		}
		if err := r.Validate(); err != nil {
			t.Fatal("evaluator produced invalid report")
		}
	})
}

func BenchmarkEvaluate(b *testing.B) {
	e := fixture(b, Remove, Absent)
	b.ReportAllocs()
	for b.Loop() {
		if _, err := Evaluate(e); err != nil {
			b.Fatal(err)
		}
	}
}

func BenchmarkEvaluateClone(b *testing.B) {
	e := cloneFixture()
	b.ReportAllocs()
	for b.Loop() {
		if _, err := EvaluateClone(e); err != nil {
			b.Fatal(err)
		}
	}
}
