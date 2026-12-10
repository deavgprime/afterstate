package audit

import (
	"encoding/json"
	"encoding/xml"
	"io"
)

// WriteApplicationJSON emits only validated, fixed-vocabulary application fields.
func WriteApplicationJSON(w io.Writer, r ApplicationReport) error {
	if err := r.Validate(); err != nil {
		return err
	}
	return json.NewEncoder(w).Encode(r)
}

func WriteApplicationJUnit(w io.Writer, r ApplicationReport) error {
	if err := r.Validate(); err != nil {
		return err
	}
	s := junitSuite{Name: "afterstate-application"}
	c := junitCase{Name: string(r.Probe) + "/" + string(r.Expectation)}
	switch r.Status {
	case Fail:
		c.Failure = &junitMessage{r.Reason}
		s.Failures++
	case Error:
		c.Error = &junitMessage{r.Reason}
		s.Errors++
	case Inconclusive, Unsupported:
		c.Skipped = &junitMessage{r.Reason}
		s.Skipped++
	}
	s.Cases = []junitCase{c}
	if r.Execution != "complete" {
		s.Cases = append(s.Cases, junitCase{Name: "execution", Error: &junitMessage{"required execution incomplete"}})
		s.Errors++
	}
	s.Tests = len(s.Cases)
	return xml.NewEncoder(w).Encode(s)
}

func WriteApplicationSARIF(w io.Writer, r ApplicationReport) error {
	if err := r.Validate(); err != nil {
		return err
	}
	results := []any{}
	if r.Status != Pass {
		level := "warning"
		if r.Status == Fail || r.Status == Error {
			level = "error"
		}
		results = append(results, map[string]any{
			"ruleId": string(r.Probe), "level": level,
			"message": map[string]string{"text": r.Reason},
		})
	}
	return json.NewEncoder(w).Encode(map[string]any{
		"version": "2.1.0", "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
		"runs": []any{map[string]any{
			"tool":        map[string]any{"driver": map[string]string{"name": "afterstate", "version": ToolVersion}},
			"invocations": []any{map[string]any{"executionSuccessful": r.Execution == "complete"}},
			"results":     results,
		}},
	})
}
