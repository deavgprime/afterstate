// Package audit evaluates supplied lifecycle evidence against explicit contracts.
// It performs no environment operations and cannot attest to evidence authenticity.
package audit

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"slices"
)

const Version = "afterstate/v1"
const ToolVersion = "0.1.0-dev"

// ErrInvalid is intentionally independent of caller data and safe to display.
var ErrInvalid = errors.New("invalid afterstate evidence")

type Operation string
type Probe string
type Expectation string
type State string
type Status string

const (
	Reset         Operation   = "reset"
	Resume        Operation   = "resume"
	Recreate      Operation   = "recreate"
	Remove        Expectation = "remove"
	Retain        Expectation = "retain"
	Observe       Expectation = "observe"
	Matching      State       = "matching"
	Changed       State       = "changed"
	Absent        State       = "absent"
	Replaced      State       = "replaced"
	Denied        State       = "denied"
	Unavailable   State       = "unsupported"
	Broken        State       = "error"
	Pass          Status      = "pass"
	Fail          Status      = "fail"
	Inconclusive  Status      = "inconclusive"
	Unsupported   Status      = "unsupported"
	Error         Status      = "error"
	NotApplicable Status      = "not_applicable"
)

// ProbeIDs returns the fixed probe vocabulary. Arbitrary labels are private data.
func ProbeIDs() []Probe {
	return []Probe{"tmp_visible", "tmp_hidden", "var_tmp_visible", "var_tmp_hidden", "cache_visible", "cache_hidden", "shm_file", "sysv_shm", "posix_mqueue", "unlinked_fd", "helper_socket", "persistent_file"}
}

type Rule struct {
	Probe       Probe       `json:"probe"`
	Expectation Expectation `json:"expectation"`
}

type Contract struct {
	Version   string    `json:"version"`
	Operation Operation `json:"operation"`
	Rules     []Rule    `json:"rules"`
}

func (c Contract) Validate() error {
	if c.Version != Version || !slices.Contains([]Operation{Reset, Resume, Recreate}, c.Operation) || len(c.Rules) == 0 || len(c.Rules) > len(ProbeIDs()) {
		return ErrInvalid
	}
	seen := make(map[Probe]bool)
	policy := false
	for _, r := range c.Rules {
		if !slices.Contains(ProbeIDs(), r.Probe) || seen[r.Probe] || !slices.Contains([]Expectation{Remove, Retain, Observe}, r.Expectation) {
			return ErrInvalid
		}
		seen[r.Probe] = true
		policy = policy || r.Expectation != Observe
	}
	if !policy {
		return ErrInvalid
	}
	return nil
}

// Fingerprint binds receipts to a normalized, validated contract.
func (c Contract) Fingerprint() (string, error) {
	if err := c.Validate(); err != nil {
		return "", err
	}
	c.Rules = slices.Clone(c.Rules)
	slices.SortFunc(c.Rules, func(a, b Rule) int {
		if a.Probe < b.Probe {
			return -1
		}
		if a.Probe > b.Probe {
			return 1
		}
		return 0
	})
	b, err := json.Marshal(c)
	if err != nil {
		return "", ErrInvalid
	}
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:]), nil
}

// Binding is operational evidence. Its identifiers are never copied to reports.
type Binding struct {
	Session    string `json:"session"`
	Attempt    string `json:"attempt"`
	Contract   string `json:"contract"`
	Generation string `json:"generation"`
	Sequence   int    `json:"sequence"`
	Phase      string `json:"phase"`
}

type Observation struct {
	Probe Probe `json:"probe"`
	State State `json:"state"`
}

type Receipt struct {
	Binding      Binding       `json:"binding"`
	Status       string        `json:"status"`
	Observations []Observation `json:"observations"`
}

type Evidence struct {
	Version     string   `json:"version"`
	Contract    Contract `json:"contract"`
	Source      string   `json:"source"`
	Destination string   `json:"destination"`
	Prepared    Receipt  `json:"prepared"`
	Transition  Receipt  `json:"transition"`
	Observed    Receipt  `json:"observed"`
	Cleanup     Receipt  `json:"cleanup"`
}

func identifier(s string) bool {
	if len(s) != 32 {
		return false
	}
	b, err := hex.DecodeString(s)
	return err == nil && hex.EncodeToString(b) == s
}

func (e Evidence) Validate() error {
	return validateLifecycle(e.Version, e.Contract, e.Source, e.Destination, []Receipt{e.Prepared, e.Transition, e.Observed, e.Cleanup})
}

func validateLifecycle(version string, contract Contract, source, destination string, receipts []Receipt) error {
	fingerprint, err := contract.Fingerprint()
	if err != nil || version != Version || !identifier(source) || !identifier(destination) {
		return ErrInvalid
	}
	if (contract.Operation == Recreate) != (source != destination) {
		return ErrInvalid
	}
	root := receipts[0].Binding
	if !identifier(root.Session) || !identifier(root.Attempt) {
		return ErrInvalid
	}
	for i, receipt := range receipts {
		b := receipt.Binding
		generation := destination
		if i == 0 {
			generation = source
		}
		if b.Session != root.Session || b.Attempt != root.Attempt || b.Contract != fingerprint || b.Generation != generation || b.Sequence != i+1 || b.Phase != []string{"prepared", "transitioned", "observed", "cleaned"}[i] {
			return ErrInvalid
		}
		if !slices.Contains([]string{"complete", "error", "unsupported", "unknown"}, receipt.Status) {
			return ErrInvalid
		}
		if receipt.Observations == nil || len(receipt.Observations) > len(ProbeIDs()) {
			return ErrInvalid
		}
		if (i == 1 || i == 3) && len(receipt.Observations) != 0 {
			return ErrInvalid
		}
		seen := make(map[Probe]bool)
		for _, o := range receipt.Observations {
			if !slices.Contains(ProbeIDs(), o.Probe) || seen[o.Probe] || !slices.Contains([]State{Matching, Changed, Absent, Replaced, Denied, Unavailable, Broken}, o.State) {
				return ErrInvalid
			}
			seen[o.Probe] = true
		}
	}
	return nil
}
