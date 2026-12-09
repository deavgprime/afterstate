package audit

import (
	"encoding/json"
	"encoding/xml"
	"io"
	"slices"
)

var reasons = []string{"preflight_missing", "probe_unsupported", "preflight_unobservable", "preflight_failed", "execution_failed", "execution_incomplete", "operation_unsupported", "observation_missing", "identity_uncertain", "access_denied", "probe_failed", "observation_only", "owned_object_absent", "owned_object_survives", "owned_marker_retained", "owned_marker_not_retained"}

func (r Report) Validate() error {
	if r.Version != Version || r.ToolVersion != ToolVersion || r.Evidence != "supplied" || !slices.Contains([]Operation{Reset, Resume, Recreate}, r.Operation) || len(r.Findings) == 0 || len(r.Findings) > len(ProbeIDs()) {
		return ErrInvalid
	}
	var counts Counts
	seen := map[Probe]bool{}
	for _, f := range r.Findings {
		if !slices.Contains(ProbeIDs(), f.Probe) || seen[f.Probe] || !slices.Contains([]Expectation{Remove, Retain, Observe}, f.Expectation) || !slices.Contains(reasons, f.Reason) {
			return ErrInvalid
		}
		seen[f.Probe] = true
		if !reasonMatches(f) {
			return ErrInvalid
		}
		switch f.Status {
		case Pass:
			counts.Pass++
		case Fail:
			counts.Fail++
		case Inconclusive:
			counts.Inconclusive++
		case Unsupported:
			counts.Unsupported++
		case Error:
			counts.Error++
		case NotApplicable:
			counts.NotApplicable++
		default:
			return ErrInvalid
		}
	}
	if counts != r.Counts {
		return ErrInvalid
	}
	switch r.Execution {
	case "error":
		if r.ExitCode != 2 {
			return ErrInvalid
		}
	case "incomplete":
		if r.ExitCode != 3 || counts.Inconclusive+counts.Unsupported == 0 || counts.Error != 0 {
			return ErrInvalid
		}
	case "complete":
		if counts.Error+counts.Inconclusive+counts.Unsupported != 0 || counts.Pass+counts.Fail == 0 {
			return ErrInvalid
		}
		if (counts.Fail > 0 && r.ExitCode != 1) || (counts.Fail == 0 && r.ExitCode != 0) {
			return ErrInvalid
		}
	default:
		return ErrInvalid
	}
	return nil
}

func reasonMatches(f Finding) bool {
	switch f.Reason {
	case "owned_object_absent":
		return f.Status == Pass && f.Expectation == Remove
	case "owned_object_survives":
		return f.Status == Fail && f.Expectation == Remove
	case "owned_marker_retained":
		return f.Status == Pass && f.Expectation == Retain
	case "owned_marker_not_retained":
		return f.Status == Fail && f.Expectation == Retain
	case "observation_only":
		return f.Status == NotApplicable && f.Expectation == Observe
	case "probe_unsupported", "operation_unsupported":
		return f.Status == Unsupported
	case "preflight_failed", "execution_failed", "probe_failed":
		return f.Status == Error
	case "preflight_missing", "preflight_unobservable", "execution_incomplete", "observation_missing", "identity_uncertain", "access_denied":
		return f.Status == Inconclusive
	}
	return false
}

// WriteJSON serializes only validated public report fields.
func WriteJSON(w io.Writer, r Report) error {
	if err := r.Validate(); err != nil {
		return err
	}
	return json.NewEncoder(w).Encode(r)
}

type junitCase struct {
	Name    string        `xml:"name,attr"`
	Failure *junitMessage `xml:"failure,omitempty"`
	Error   *junitMessage `xml:"error,omitempty"`
	Skipped *junitMessage `xml:"skipped,omitempty"`
}
type junitMessage struct {
	Message string `xml:"message,attr"`
}
type junitSuite struct {
	XMLName  xml.Name    `xml:"testsuite"`
	Name     string      `xml:"name,attr"`
	Tests    int         `xml:"tests,attr"`
	Failures int         `xml:"failures,attr"`
	Errors   int         `xml:"errors,attr"`
	Skipped  int         `xml:"skipped,attr"`
	Cases    []junitCase `xml:"testcase"`
}

func WriteJUnit(w io.Writer, r Report) error {
	if err := r.Validate(); err != nil {
		return err
	}
	s := junitSuite{Name: "afterstate"}
	for _, f := range r.Findings {
		c := junitCase{Name: string(f.Probe) + "/" + string(f.Expectation)}
		switch f.Status {
		case Fail:
			c.Failure = &junitMessage{f.Reason}
			s.Failures++
		case Error:
			c.Error = &junitMessage{f.Reason}
			s.Errors++
		case Unsupported, Inconclusive, NotApplicable:
			c.Skipped = &junitMessage{f.Reason}
			s.Skipped++
		}
		s.Cases = append(s.Cases, c)
	}
	if r.Execution != "complete" {
		s.Cases = append(s.Cases, junitCase{Name: "execution", Error: &junitMessage{"required execution incomplete"}})
		s.Errors++
	}
	s.Tests = len(s.Cases)
	return xml.NewEncoder(w).Encode(s)
}

// WriteSARIF emits runtime results without fabricated source-code locations.
func WriteSARIF(w io.Writer, r Report) error {
	if err := r.Validate(); err != nil {
		return err
	}
	results := []any{}
	for _, f := range r.Findings {
		if f.Status == Pass || f.Status == NotApplicable {
			continue
		}
		level := "warning"
		if f.Status == Fail || f.Status == Error {
			level = "error"
		}
		results = append(results, map[string]any{"ruleId": string(f.Probe), "level": level, "message": map[string]string{"text": f.Reason}})
	}
	return json.NewEncoder(w).Encode(map[string]any{
		"version": "2.1.0", "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
		"runs": []any{map[string]any{"tool": map[string]any{"driver": map[string]string{"name": "afterstate", "version": ToolVersion}}, "invocations": []any{map[string]any{"executionSuccessful": r.Execution == "complete"}}, "results": results}},
	})
}
