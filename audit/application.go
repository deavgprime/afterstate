package audit

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"slices"
)

const ApplicationVersion = "afterstate/application/v1"
const DatabaseRecord Probe = "database_record"

// ApplicationContract checks one registered logical record, not storage erasure.
type ApplicationContract struct {
	Version     string      `json:"version"`
	Operation   Operation   `json:"operation"`
	Probe       Probe       `json:"probe"`
	Expectation Expectation `json:"expectation"`
}

func (c ApplicationContract) Validate() error {
	valid := (c.Operation == Reset && c.Expectation == Remove) || (c.Operation == Resume && c.Expectation == Retain)
	if c.Version != ApplicationVersion || c.Probe != DatabaseRecord || !valid {
		return ErrInvalid
	}
	return nil
}

func (c ApplicationContract) Fingerprint() (string, error) {
	if c.Validate() != nil {
		return "", ErrInvalid
	}
	b, err := json.Marshal(c)
	if err != nil {
		return "", ErrInvalid
	}
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:]), nil
}

// ApplicationBinding contains private aliases registered by the collector.
// Store identity is independent of an agent workspace generation.
type ApplicationBinding struct {
	Session  string `json:"session"`
	Attempt  string `json:"attempt"`
	Contract string `json:"contract"`
	Store    string `json:"store"`
	Record   string `json:"record"`
	Sequence int    `json:"sequence"`
	Phase    string `json:"phase"`
}

type ApplicationObservation struct {
	Continuity string `json:"continuity"`
	State      State  `json:"state"`
}

type ApplicationReceipt struct {
	Binding      ApplicationBinding       `json:"binding"`
	Status       string                   `json:"status"`
	Observations []ApplicationObservation `json:"observations"`
}

type ApplicationEvidence struct {
	Version    string              `json:"version"`
	Contract   ApplicationContract `json:"contract"`
	Store      string              `json:"store"`
	Record     string              `json:"record"`
	Prepared   ApplicationReceipt  `json:"prepared"`
	Transition ApplicationReceipt  `json:"transition"`
	Observed   ApplicationReceipt  `json:"observed"`
	Cleanup    ApplicationReceipt  `json:"cleanup"`
}

// ApplicationExpected must come from the active workflow's trusted ledger,
// never from the evidence being checked. It rejects substitution across runs;
// it does not authenticate a collector or provide global replay prevention.
type ApplicationExpected struct {
	Session  string `json:"session"`
	Attempt  string `json:"attempt"`
	Contract string `json:"contract"`
	Store    string `json:"store"`
	Record   string `json:"record"`
}

func (e ApplicationEvidence) Validate() error {
	fingerprint, err := e.Contract.Fingerprint()
	root := e.Prepared.Binding
	if err != nil || e.Version != ApplicationVersion || !identifier(e.Store) || !identifier(e.Record) || !identifier(root.Session) || !identifier(root.Attempt) {
		return ErrInvalid
	}
	for i, r := range []ApplicationReceipt{e.Prepared, e.Transition, e.Observed, e.Cleanup} {
		b := r.Binding
		if b.Session != root.Session || b.Attempt != root.Attempt || b.Contract != fingerprint || b.Store != e.Store || b.Record != e.Record || b.Sequence != i+1 || b.Phase != []string{"prepared", "transitioned", "observed", "cleaned"}[i] {
			return ErrInvalid
		}
		if !slices.Contains([]string{"complete", "error", "unsupported", "unknown"}, r.Status) || r.Observations == nil || len(r.Observations) > 1 || ((i == 1 || i == 3) && len(r.Observations) != 0) {
			return ErrInvalid
		}
		for _, o := range r.Observations {
			if !slices.Contains([]string{"verified", "changed", "unknown", "denied", "unsupported", "error"}, o.Continuity) || !slices.Contains([]State{Matching, Changed, Absent, Replaced, Denied, Unavailable, Broken}, o.State) {
				return ErrInvalid
			}
		}
	}
	return nil
}

func (e ApplicationEvidence) ValidateFor(expected ApplicationExpected) error {
	if e.Validate() != nil || !identifier(expected.Session) || !identifier(expected.Attempt) || !digestValid(expected.Contract) || !identifier(expected.Store) || !identifier(expected.Record) {
		return ErrInvalid
	}
	b := e.Prepared.Binding
	if expected != (ApplicationExpected{b.Session, b.Attempt, b.Contract, b.Store, b.Record}) {
		return ErrInvalid
	}
	return nil
}

func DecodeApplicationEvidence(r io.Reader) (ApplicationEvidence, error) {
	var e ApplicationEvidence
	if err := DecodeStrict(r, &e); err != nil {
		return e, err
	}
	return e, e.Validate()
}

// ApplicationReport excludes operational identities, keys and marker contents.
type ApplicationReport struct {
	ToolVersion string      `json:"tool_version"`
	Version     string      `json:"version"`
	Evidence    string      `json:"evidence"`
	Operation   Operation   `json:"operation"`
	Probe       Probe       `json:"probe"`
	Expectation Expectation `json:"expectation"`
	Status      Status      `json:"status"`
	Reason      string      `json:"reason"`
	Counts      Counts      `json:"counts"`
	Execution   string      `json:"execution"`
	ExitCode    int         `json:"exit_code"`
}

// EvaluateApplication evaluates supplied evidence without authenticating its
// source or checking that it belongs to the current workflow attempt.
func EvaluateApplication(e ApplicationEvidence) (ApplicationReport, error) {
	if e.Validate() != nil {
		return ApplicationReport{}, ErrInvalid
	}
	r := ApplicationReport{ToolVersion: ToolVersion, Version: ApplicationVersion, Evidence: "supplied", Operation: e.Contract.Operation, Probe: DatabaseRecord, Expectation: e.Contract.Expectation, Execution: "complete"}
	r.Status, r.Reason = applicationObservation(e.Observed.Observations, e.Contract.Expectation, false)
	status, reason := applicationObservation(e.Prepared.Observations, e.Contract.Expectation, true)
	if status != Pass && applicationSeverity(status) >= applicationSeverity(r.Status) {
		r.Status, r.Reason = status, reason
	}
	for _, receipt := range []ApplicationReceipt{e.Prepared, e.Transition, e.Observed} {
		status, reason = Pass, ""
		switch receipt.Status {
		case "error":
			status, reason = Error, "execution_failed"
		case "unknown":
			status, reason = Inconclusive, "execution_incomplete"
		case "unsupported":
			status, reason = Unsupported, "operation_unsupported"
		}
		if status != Pass && applicationSeverity(status) >= applicationSeverity(r.Status) {
			r.Status, r.Reason = status, reason
		}
	}
	r.Counts = applicationCounts(r.Status)
	switch {
	case e.Cleanup.Status != "complete" || r.Status == Error:
		r.Execution, r.ExitCode = "error", 2
	case r.Status == Inconclusive || r.Status == Unsupported:
		r.Execution, r.ExitCode = "incomplete", 3
	case r.Status == Fail:
		r.ExitCode = 1
	}
	return r, nil
}

func EvaluateApplicationFor(e ApplicationEvidence, expected ApplicationExpected) (ApplicationReport, error) {
	if e.ValidateFor(expected) != nil {
		return ApplicationReport{}, ErrInvalid
	}
	return EvaluateApplication(e)
}

func applicationObservation(observations []ApplicationObservation, expectation Expectation, preflight bool) (Status, string) {
	if len(observations) == 0 {
		if preflight {
			return Inconclusive, "preflight_missing"
		}
		return Inconclusive, "observation_missing"
	}
	o := observations[0]
	if o.Continuity == "error" {
		return Error, "store_probe_failed"
	}
	if o.State == Broken {
		return Error, "probe_failed"
	}
	if preflight && (o.State == Changed || o.State == Absent) {
		return Error, "preflight_failed"
	}
	switch o.Continuity {
	case "changed", "unknown":
		return Inconclusive, "store_identity_uncertain"
	case "denied":
		return Inconclusive, "store_access_denied"
	case "unsupported":
		return Unsupported, "store_unsupported"
	}
	if preflight && o.State != Matching {
		if o.State == Unavailable {
			return Unsupported, "probe_unsupported"
		}
		return Inconclusive, "preflight_unobservable"
	}
	status, reason := classify(expectation, o.State)
	if preflight {
		return Pass, "owned_marker_retained"
	}
	switch reason {
	case "owned_object_absent":
		reason = "owned_record_absent"
	case "owned_object_survives":
		reason = "owned_record_survives"
	}
	return status, reason
}

func applicationSeverity(status Status) int {
	switch status {
	case Error:
		return 4
	case Inconclusive:
		return 3
	case Unsupported:
		return 2
	case Fail:
		return 1
	}
	return 0
}

func applicationCounts(status Status) Counts {
	var counts Counts
	switch status {
	case Pass:
		counts.Pass = 1
	case Fail:
		counts.Fail = 1
	case Inconclusive:
		counts.Inconclusive = 1
	case Unsupported:
		counts.Unsupported = 1
	case Error:
		counts.Error = 1
	}
	return counts
}

func (r ApplicationReport) Validate() error {
	c := ApplicationContract{r.Version, r.Operation, r.Probe, r.Expectation}
	if c.Validate() != nil || r.ToolVersion != ToolVersion || r.Evidence != "supplied" || !slices.Contains([]Status{Pass, Fail, Inconclusive, Unsupported, Error}, r.Status) || r.Counts != applicationCounts(r.Status) {
		return ErrInvalid
	}
	reason := r.Reason
	switch reason {
	case "owned_record_absent":
		reason = "owned_object_absent"
	case "owned_record_survives":
		reason = "owned_object_survives"
	case "store_identity_uncertain", "store_access_denied":
		reason = "identity_uncertain"
	case "store_unsupported":
		reason = "probe_unsupported"
	case "store_probe_failed":
		reason = "probe_failed"
	case "owned_object_absent", "owned_object_survives", "observation_only":
		return ErrInvalid
	}
	if !reasonMatches(Finding{r.Probe, r.Expectation, r.Status, reason}) {
		return ErrInvalid
	}
	switch r.Execution {
	case "error":
		if r.ExitCode == 2 {
			return nil
		}
	case "incomplete":
		if r.ExitCode == 3 && (r.Status == Inconclusive || r.Status == Unsupported) {
			return nil
		}
	case "complete":
		if (r.Status == Pass && r.ExitCode == 0) || (r.Status == Fail && r.ExitCode == 1) {
			return nil
		}
	}
	return ErrInvalid
}
