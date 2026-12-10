package audit

import (
	"encoding/json"
	"encoding/xml"
	"io"
)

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
