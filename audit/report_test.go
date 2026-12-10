package audit

import (
	"bytes"
	"encoding/json"
	"encoding/xml"
	"io"
	"strings"
	"testing"
)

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
