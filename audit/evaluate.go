package audit

import "slices"

type Finding struct {
	Probe       Probe       `json:"probe"`
	Expectation Expectation `json:"expectation"`
	Status      Status      `json:"status"`
	Reason      string      `json:"reason"`
}

type Counts struct {
	Pass          int `json:"pass"`
	Fail          int `json:"fail"`
	Inconclusive  int `json:"inconclusive"`
	Unsupported   int `json:"unsupported"`
	Error         int `json:"error"`
	NotApplicable int `json:"not_applicable"`
}

// Report contains fixed vocabulary and counts only. Operational identifiers,
// arbitrary error strings and caller labels are deliberately absent.
type Report struct {
	ToolVersion string    `json:"tool_version"`
	Version     string    `json:"version"`
	Evidence    string    `json:"evidence"`
	Operation   Operation `json:"operation"`
	Findings    []Finding `json:"findings"`
	Counts      Counts    `json:"counts"`
	Execution   string    `json:"execution"`
	ExitCode    int       `json:"exit_code"`
}

func Evaluate(e Evidence) (Report, error) {
	if err := e.Validate(); err != nil {
		return Report{}, err
	}
	r := evaluateBoundaryFindings(e.Contract, e.Prepared, e.Transition, e.Observed)
	switch {
	case e.Cleanup.Status != "complete" || r.Counts.Error > 0:
		r.Execution, r.ExitCode = "error", 2
	case r.Counts.Inconclusive+r.Counts.Unsupported > 0:
		r.Execution, r.ExitCode = "incomplete", 3
	case r.Counts.Fail > 0:
		r.ExitCode = 1
	}
	return r, nil
}

// evaluateBoundaryFindings is shared by intermediate and final evaluation.
func evaluateBoundaryFindings(contract Contract, prepared, transition, observed Receipt) Report {
	r := Report{Version: Version, ToolVersion: ToolVersion, Evidence: "supplied", Operation: contract.Operation, Execution: "complete", Findings: []Finding{}}
	before, after := map[Probe]State{}, map[Probe]State{}
	for _, o := range prepared.Observations {
		before[o.Probe] = o.State
	}
	for _, o := range observed.Observations {
		after[o.Probe] = o.State
	}
	for _, rule := range contract.Rules {
		status, reason := classify(rule.Expectation, after[rule.Probe])
		if before[rule.Probe] != Matching && status != Error {
			status, reason = Inconclusive, "preflight_missing"
			switch before[rule.Probe] {
			case Unavailable:
				status, reason = Unsupported, "probe_unsupported"
			case Denied, Replaced:
				status, reason = Inconclusive, "preflight_unobservable"
			case Changed, Absent, Broken:
				status, reason = Error, "preflight_failed"
			}
		}
		for _, receipt := range []Receipt{prepared, transition, observed} {
			if receipt.Status == "error" {
				status, reason = Error, "execution_failed"
				break
			}
			if receipt.Status == "unknown" && status != Error {
				status, reason = Inconclusive, "execution_incomplete"
			}
			if receipt.Status == "unsupported" && status != Error {
				status, reason = Unsupported, "operation_unsupported"
			}
		}
		r.Findings = append(r.Findings, Finding{rule.Probe, rule.Expectation, status, reason})
	}
	slices.SortFunc(r.Findings, func(a, b Finding) int {
		if a.Probe < b.Probe {
			return -1
		}
		if a.Probe > b.Probe {
			return 1
		}
		return 0
	})
	for _, f := range r.Findings {
		switch f.Status {
		case Pass:
			r.Counts.Pass++
		case Fail:
			r.Counts.Fail++
		case Inconclusive:
			r.Counts.Inconclusive++
		case Unsupported:
			r.Counts.Unsupported++
		case Error:
			r.Counts.Error++
		case NotApplicable:
			r.Counts.NotApplicable++
		}
	}
	return r
}

func classify(expectation Expectation, state State) (Status, string) {
	switch state {
	case "":
		return Inconclusive, "observation_missing"
	case Replaced:
		return Inconclusive, "identity_uncertain"
	case Denied:
		return Inconclusive, "access_denied"
	case Unavailable:
		return Unsupported, "probe_unsupported"
	case Broken:
		return Error, "probe_failed"
	}
	if expectation == Observe {
		return NotApplicable, "observation_only"
	}
	if expectation == Remove {
		if state == Absent {
			return Pass, "owned_object_absent"
		}
		return Fail, "owned_object_survives"
	}
	if state == Matching {
		return Pass, "owned_marker_retained"
	}
	return Fail, "owned_marker_not_retained"
}
