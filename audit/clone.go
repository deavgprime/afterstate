package audit

import (
	"encoding/hex"
	"slices"
)

const (
	Distinct Expectation = "distinct"
	Replay   Expectation = "replay"
)

type Block struct {
	Index  int    `json:"index"`
	Digest string `json:"digest"`
}
type Continuation struct {
	Instance  string  `json:"instance"`
	Process   string  `json:"process"`
	Snapshot  string  `json:"snapshot"`
	WarmState string  `json:"warm_state"`
	Token     string  `json:"token"`
	Restore   string  `json:"restore"`
	Blocks    []Block `json:"blocks"`
}
type CloneEvidence struct {
	Version       string         `json:"version"`
	Boundary      string         `json:"boundary"`
	Consumer      string         `json:"consumer"`
	Source        string         `json:"source"`
	Expectation   Expectation    `json:"expectation"`
	Snapshot      string         `json:"snapshot"`
	WarmState     string         `json:"warm_state"`
	Dump          string         `json:"dump"`
	Cleanup       string         `json:"cleanup"`
	BlockBytes    int            `json:"block_bytes"`
	Continuations []Continuation `json:"continuations"`
}

func digestValid(s string) bool {
	if len(s) != 64 {
		return false
	}
	b, err := hex.DecodeString(s)
	return err == nil && hex.EncodeToString(b) == s
}
func (e CloneEvidence) Validate() error {
	if e.Version != Version || e.Boundary != "process" || e.Consumer != "guest" || !slices.Contains([]string{"python_random", "openssl_random", "kernel_random"}, e.Source) || !slices.Contains([]Expectation{Distinct, Replay}, e.Expectation) || !digestValid(e.Snapshot) || !digestValid(e.WarmState) || e.BlockBytes != 32 || len(e.Continuations) != 4 {
		return ErrInvalid
	}
	if !slices.Contains([]string{"complete", "error", "unsupported", "unknown"}, e.Dump) || !slices.Contains([]string{"complete", "error", "unknown"}, e.Cleanup) {
		return ErrInvalid
	}
	instances, processes, tokens := map[string]bool{}, map[string]bool{}, map[string]bool{}
	for _, c := range e.Continuations {
		if !identifier(c.Instance) || !identifier(c.Process) || !identifier(c.Token) || instances[c.Instance] || processes[c.Process] || tokens[c.Token] || c.Snapshot != e.Snapshot || c.WarmState != e.WarmState || !slices.Contains([]string{"complete", "error", "unsupported", "unknown"}, c.Restore) {
			return ErrInvalid
		}
		instances[c.Instance] = true
		processes[c.Process] = true
		tokens[c.Token] = true
		if len(c.Blocks) != 32 {
			return ErrInvalid
		}
		seen := map[int]bool{}
		for _, b := range c.Blocks {
			if b.Index < 0 || b.Index >= 32 || seen[b.Index] || !digestValid(b.Digest) {
				return ErrInvalid
			}
			seen[b.Index] = true
		}
	}
	return nil
}

type CloneReport struct {
	ToolVersion  string      `json:"tool_version"`
	Version      string      `json:"version"`
	Evidence     string      `json:"evidence"`
	Boundary     string      `json:"boundary"`
	Consumer     string      `json:"consumer"`
	Source       string      `json:"source"`
	Expectation  Expectation `json:"expectation"`
	Status       Status      `json:"status"`
	Reason       string      `json:"reason"`
	AlignedPairs int         `json:"aligned_pairs"`
	EqualPairs   int         `json:"equal_pairs"`
	ExitCode     int         `json:"exit_code"`
}

// EvaluateClone detects aligned equality only. It does not estimate entropy,
// independence, shifted overlap, or the behavior of a separate inference service.
func EvaluateClone(e CloneEvidence) (CloneReport, error) {
	if err := e.Validate(); err != nil {
		return CloneReport{}, err
	}
	r := CloneReport{Version: Version, ToolVersion: ToolVersion, Evidence: "supplied", Boundary: e.Boundary, Consumer: e.Consumer, Source: e.Source, Expectation: e.Expectation, Status: Pass, Reason: "no_aligned_repetition_observed"}
	blocks := make([][]string, 4)
	for i, c := range e.Continuations {
		blocks[i] = make([]string, 32)
		for _, b := range c.Blocks {
			blocks[i][b.Index] = b.Digest
		}
	}
	for a := 0; a < 4; a++ {
		for b := a + 1; b < 4; b++ {
			for i := 0; i < 32; i++ {
				r.AlignedPairs++
				if blocks[a][i] == blocks[b][i] {
					r.EqualPairs++
				}
			}
		}
	}
	if e.Expectation == Distinct && r.EqualPairs > 0 {
		r.Status, r.Reason, r.ExitCode = Fail, "aligned_repetition_observed", 1
	}
	if e.Expectation == Replay {
		r.Reason = "aligned_replay_observed"
		if r.EqualPairs != r.AlignedPairs {
			r.Status, r.Reason, r.ExitCode = Fail, "aligned_replay_differs", 1
		}
	}
	states := []string{e.Dump}
	for _, c := range e.Continuations {
		states = append(states, c.Restore)
	}
	for _, state := range states {
		if state != "complete" && r.Status != Error {
			r.Status, r.Reason, r.ExitCode = Inconclusive, "restore_unverified", 3
		}
		if state == "error" {
			r.Status, r.Reason, r.ExitCode = Error, "restore_failed", 2
		}
	}
	if e.Cleanup != "complete" {
		r.Status, r.Reason, r.ExitCode = Error, "cleanup_incomplete", 2
	}
	return r, nil
}
