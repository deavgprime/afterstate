package audit

import (
	"encoding/json"
	"encoding/xml"
	"io"
	"slices"
)

func DecodeCloneEvidence(reader io.Reader) (CloneEvidence, error) {
	var e CloneEvidence
	if err := DecodeStrict(reader, &e); err != nil {
		return e, err
	}
	return e, e.Validate()
}
func (r CloneReport) Validate() error {
	if r.Version != Version || r.ToolVersion != ToolVersion || r.Evidence != "supplied" || r.Boundary != "process" || r.Consumer != "guest" || !slices.Contains([]string{"python_random", "openssl_random", "kernel_random"}, r.Source) || !slices.Contains([]Expectation{Distinct, Replay}, r.Expectation) || r.AlignedPairs != 192 || r.EqualPairs < 0 || r.EqualPairs > 192 {
		return ErrInvalid
	}
	switch r.Status {
	case Pass:
		if r.ExitCode != 0 {
			return ErrInvalid
		}
		if r.Expectation == Distinct && (r.EqualPairs != 0 || r.Reason != "no_aligned_repetition_observed") {
			return ErrInvalid
		}
		if r.Expectation == Replay && (r.EqualPairs != 192 || r.Reason != "aligned_replay_observed") {
			return ErrInvalid
		}
	case Fail:
		if r.ExitCode != 1 {
			return ErrInvalid
		}
		if r.Expectation == Distinct && (r.EqualPairs == 0 || r.Reason != "aligned_repetition_observed") {
			return ErrInvalid
		}
		if r.Expectation == Replay && (r.EqualPairs == 192 || r.Reason != "aligned_replay_differs") {
			return ErrInvalid
		}
	case Inconclusive:
		if r.ExitCode != 3 || r.Reason != "restore_unverified" {
			return ErrInvalid
		}
	case Error:
		if r.ExitCode != 2 || !slices.Contains([]string{"restore_failed", "cleanup_incomplete"}, r.Reason) {
			return ErrInvalid
		}
	default:
		return ErrInvalid
	}
	return nil
}
func WriteCloneJSON(w io.Writer, r CloneReport) error {
	if err := r.Validate(); err != nil {
		return err
	}
	return json.NewEncoder(w).Encode(r)
}
func WriteCloneJUnit(w io.Writer, r CloneReport) error {
	if err := r.Validate(); err != nil {
		return err
	}
	s := junitSuite{Name: "afterstate-process-clone", Tests: 1}
	c := junitCase{Name: r.Source + "/" + string(r.Expectation)}
	switch r.Status {
	case Fail:
		c.Failure = &junitMessage{r.Reason}
		s.Failures = 1
	case Error, Inconclusive:
		c.Error = &junitMessage{r.Reason}
		s.Errors = 1
	}
	s.Cases = []junitCase{c}
	return xml.NewEncoder(w).Encode(s)
}
func WriteCloneSARIF(w io.Writer, r CloneReport) error {
	if err := r.Validate(); err != nil {
		return err
	}
	results := []any{}
	if r.Status != Pass {
		results = append(results, map[string]any{"ruleId": r.Source, "level": "warning", "message": map[string]string{"text": r.Reason}})
	}
	return json.NewEncoder(w).Encode(map[string]any{"version": "2.1.0", "$schema": "https://json.schemastore.org/sarif-2.1.0.json", "runs": []any{map[string]any{"tool": map[string]any{"driver": map[string]string{"name": "afterstate", "version": ToolVersion}}, "invocations": []any{map[string]any{"executionSuccessful": r.ExitCode < 2}}, "results": results}}})
}
