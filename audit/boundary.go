package audit

import "io"

const BoundaryVersion = "afterstate/boundary/v1"

// BoundaryEvidence describes an intermediate transition without a disposal receipt.
// It is supplied evidence, not an attestation or an allocation permit.
type BoundaryEvidence struct {
	Version     string   `json:"version"`
	Contract    Contract `json:"contract"`
	Source      string   `json:"source"`
	Destination string   `json:"destination"`
	Prepared    Receipt  `json:"prepared"`
	Transition  Receipt  `json:"transition"`
	Observed    Receipt  `json:"observed"`
}

// BoundaryExpectation must come from the coordinator's current transition, not
// from the evidence being evaluated. Lease fencing remains its responsibility.
type BoundaryExpectation struct {
	Session     string `json:"session"`
	Attempt     string `json:"attempt"`
	Contract    string `json:"contract"`
	Source      string `json:"source"`
	Destination string `json:"destination"`
}

// BoundaryReport deliberately has no final-cleanup or overall usability field.
// Verified means only that all declared removal requirements passed.
type BoundaryReport struct {
	ToolVersion string    `json:"tool_version"`
	Version     string    `json:"version"`
	Evidence    string    `json:"evidence"`
	Operation   Operation `json:"operation"`
	Decision    string    `json:"decision"`
	Findings    []Finding `json:"findings"`
	Counts      Counts    `json:"counts"`
}

func (e BoundaryEvidence) Validate() error {
	if e.Version != BoundaryVersion || (e.Contract.Operation != Reset && e.Contract.Operation != Recreate) {
		return ErrInvalid
	}
	for _, rule := range e.Contract.Rules {
		if rule.Expectation != Remove {
			return ErrInvalid
		}
	}
	return validateLifecycle(Version, e.Contract, e.Source, e.Destination, []Receipt{e.Prepared, e.Transition, e.Observed})
}

func DecodeBoundaryEvidence(r io.Reader) (BoundaryEvidence, error) {
	var e BoundaryEvidence
	if err := DecodeStrict(r, &e); err != nil {
		return e, err
	}
	return e, e.Validate()
}

func EvaluateBoundary(e BoundaryEvidence, expected BoundaryExpectation) (BoundaryReport, error) {
	if err := e.Validate(); err != nil {
		return BoundaryReport{}, err
	}
	binding := e.Prepared.Binding
	if expected.Session != binding.Session || expected.Attempt != binding.Attempt ||
		expected.Contract != binding.Contract || expected.Source != e.Source || expected.Destination != e.Destination {
		return BoundaryReport{}, ErrInvalid
	}
	r := evaluateBoundaryFindings(e.Contract, e.Prepared, e.Transition, e.Observed)
	decision := "verified"
	switch {
	case r.Counts.Error+r.Counts.Inconclusive+r.Counts.Unsupported > 0:
		decision = "unknown"
	case r.Counts.Fail > 0:
		decision = "failed"
	}
	return BoundaryReport{ToolVersion: ToolVersion, Version: BoundaryVersion, Evidence: "supplied",
		Operation: r.Operation, Decision: decision, Findings: r.Findings, Counts: r.Counts}, nil
}
