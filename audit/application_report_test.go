package audit

import (
	"bytes"
	"encoding/json"
	"encoding/xml"
	"io"
	"os"
	"strings"
	"testing"
)

func TestApplicationReports(t *testing.T) {
	data, err := os.ReadFile("../examples/evidence/application-removed.json")
	if err != nil {
		t.Fatal(err)
	}
	base, err := DecodeApplicationEvidence(bytes.NewReader(data))
	if err != nil {
		t.Fatal(err)
	}
	for _, state := range []State{Absent, Matching, Denied, Unavailable, Broken, Replaced} {
		for _, cleanup := range []string{"complete", "unknown", "error"} {
			e := base
			e.Observed.Observations = []ApplicationObservation{{Continuity: "verified", State: state}}
			e.Cleanup.Status = cleanup
			r, err := EvaluateApplication(e)
			if err != nil {
				t.Fatal(err)
			}
			for name, write := range map[string]func(io.Writer, ApplicationReport) error{
				"json": WriteApplicationJSON, "junit": WriteApplicationJUnit, "sarif": WriteApplicationSARIF,
			} {
				var out bytes.Buffer
				if err := write(&out, r); err != nil {
					t.Fatal(name, err)
				}
				for _, private := range []string{base.Store, base.Record, base.Prepared.Binding.Session, base.Prepared.Binding.Attempt, base.Prepared.Binding.Contract} {
					if strings.Contains(out.String(), private) {
						t.Fatal("private binding in public output")
					}
				}
				switch name {
				case "json":
					var decoded ApplicationReport
					if json.Unmarshal(out.Bytes(), &decoded) != nil || decoded != r {
						t.Fatal("JSON report differs")
					}
				case "junit":
					var suite junitSuite
					if xml.Unmarshal(out.Bytes(), &suite) != nil || suite.Tests != len(suite.Cases) || (r.ExitCode >= 2 && suite.Errors == 0) || (r.ExitCode == 1 && suite.Failures == 0) {
						t.Fatal("JUnit hides incomplete execution or a violation")
					}
				case "sarif":
					var document struct {
						Runs []struct {
							Invocations []struct {
								Success bool `json:"executionSuccessful"`
							} `json:"invocations"`
						} `json:"runs"`
					}
					if json.Unmarshal(out.Bytes(), &document) != nil || len(document.Runs) != 1 || len(document.Runs[0].Invocations) != 1 || document.Runs[0].Invocations[0].Success != (r.ExitCode < 2) {
						t.Fatal("SARIF execution status differs")
					}
				}
				invalid := r
				invalid.Reason = "private-database-path-key-value"
				out.Reset()
				if write(&out, invalid) == nil || out.Len() != 0 {
					t.Fatal("invalid report disclosed caller data")
				}
			}
		}
	}
}
