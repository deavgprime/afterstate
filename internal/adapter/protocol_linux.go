//go:build linux

package adapter

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"github.com/deavgprime/afterstate/audit"
	"github.com/deavgprime/afterstate/internal/probe"
	"github.com/deavgprime/afterstate/internal/safefile"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"path/filepath"
	"slices"
	"time"
)

const ProtocolVersion = "afterstate/adapter/v1"

var ErrUnsupported = errors.New("required adapter capability unavailable")
var operations = []string{"capabilities", "create", "prepare", "reset", "resume", "recreate", "observe", "cleanup", "reconcile"}

type Request struct {
	Version   string         `json:"version"`
	Request   string         `json:"request"`
	Session   string         `json:"session"`
	Operation string         `json:"operation"`
	Contract  audit.Contract `json:"contract"`
}
type Response struct {
	Version      string              `json:"version"`
	Request      string              `json:"request"`
	Session      string              `json:"session"`
	Operation    string              `json:"operation"`
	Status       string              `json:"status"`
	Capabilities []string            `json:"capabilities"`
	Generation   string              `json:"generation"`
	Allocations  int                 `json:"allocations"`
	Observations []audit.Observation `json:"observations"`
}

func invoke(ctx context.Context, executable string, q Request) (Response, error) {
	var r Response
	b, err := json.Marshal(q)
	if err != nil {
		return r, ErrCommand
	}
	bounded, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	b, err = Command(bounded, executable, nil, b)
	if err != nil {
		return r, err
	}
	if audit.DecodeStrict(bytes.NewReader(b), &r) != nil {
		return r, ErrCommand
	}
	if r.Version != ProtocolVersion || r.Request != q.Request || r.Session != q.Session || r.Operation != q.Operation || r.Allocations < 0 || r.Allocations > 16 || !slices.Contains([]string{"complete", "error", "unsupported", "unknown"}, r.Status) || len(r.Observations) > len(audit.ProbeIDs()) {
		return r, ErrCommand
	}
	seen := map[string]bool{}
	for _, c := range r.Capabilities {
		if !slices.Contains(operations, c) || seen[c] {
			return r, ErrCommand
		}
		seen[c] = true
	}
	if r.Status == "unsupported" {
		return r, ErrUnsupported
	}
	if r.Status != "complete" {
		return r, ErrCommand
	}
	if r.Generation != "" && !validHex(r.Generation, 32) {
		return r, ErrCommand
	}
	return r, nil
}
func executableIdentity(path string) (string, error) {
	if !filepath.IsAbs(path) {
		return "", ErrCommand
	}
	fd, err := unix.Open(path, unix.O_RDONLY|unix.O_NONBLOCK|unix.O_CLOEXEC, 0)
	if err != nil {
		return "", ErrCommand
	}
	f := os.NewFile(uintptr(fd), "adapter-executable")
	defer func() { _ = f.Close() }()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Size() > 64<<20 {
		return "", ErrCommand
	}
	h := sha256.New()
	if n, err := io.Copy(h, io.LimitReader(f, (64<<20)+1)); err != nil || n > 64<<20 {
		return "", ErrCommand
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

func RunExecutable(ctx context.Context, executable, workdir string, c audit.Contract) (report audit.Report, runErr error) {
	if c.Validate() != nil {
		return report, audit.ErrInvalid
	}
	identity, err := executableIdentity(executable)
	if err != nil {
		return report, err
	}
	s, err := OpenStore(workdir)
	if err != nil {
		return report, err
	}
	defer func() { _ = s.Close() }()
	if _, err := s.Read(); !os.IsNotExist(err) {
		return report, ErrJournal
	}
	token, err := probe.ID()
	if err != nil {
		return report, ErrCommand
	}
	fingerprint, _ := c.Fingerprint()
	j := Journal{Contract: fingerprint, Version: "afterstate/journal/v1", Token: token, Endpoint: executable, Engine: identity, Phase: "intent", Containers: []string{}, Volumes: []string{}}
	if err := s.Write(j); err != nil {
		return report, err
	}
	call := func(ctx context.Context, operation string) (Response, error) {
		id, err := probe.ID()
		if err != nil {
			return Response{}, ErrCommand
		}
		return invoke(ctx, executable, Request{ProtocolVersion, id, token, operation, c})
	}
	allocated := false
	cleaned := false
	cleanup := func() error {
		cleanctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
		defer cancel()
		if _, err := call(cleanctx, "cleanup"); err != nil {
			return err
		}
		r, err := call(cleanctx, "reconcile")
		if err != nil || r.Allocations != 0 {
			return ErrCommand
		}
		j.Phase = "cleaned"
		if err := s.Write(j); err != nil {
			return err
		}
		cleaned = true
		return nil
	}
	defer func() {
		if allocated && !cleaned {
			if cleanup() != nil {
				runErr = ErrCommand
			}
		}
	}()
	capabilities, err := call(ctx, "capabilities")
	if err != nil {
		return report, err
	}
	for _, operation := range []string{"create", "prepare", string(c.Operation), "observe", "cleanup", "reconcile"} {
		if !slices.Contains(capabilities.Capabilities, operation) {
			return report, ErrUnsupported
		}
	}
	allocated = true
	created, err := call(ctx, "create")
	if err != nil {
		return report, err
	}
	if !validHex(created.Generation, 32) {
		return report, ErrCommand
	}
	prepared, err := call(ctx, "prepare")
	if err != nil {
		return report, err
	}
	if prepared.Generation != created.Generation {
		return report, ErrCommand
	}
	transition, err := call(ctx, string(c.Operation))
	if err != nil {
		return report, err
	}
	observed, err := call(ctx, "observe")
	if err != nil {
		return report, err
	}
	if observed.Generation != transition.Generation {
		return report, ErrCommand
	}
	attempt, err := probe.ID()
	if err != nil {
		return report, ErrCommand
	}
	e := audit.Evidence{Version: audit.Version, Contract: c, Source: created.Generation, Destination: transition.Generation}
	for i, r := range []*audit.Receipt{&e.Prepared, &e.Transition, &e.Observed, &e.Cleanup} {
		generation := e.Destination
		if i == 0 {
			generation = e.Source
		}
		*r = audit.Receipt{Binding: audit.Binding{Session: token, Attempt: attempt, Contract: fingerprint, Generation: generation, Sequence: i + 1, Phase: []string{"prepared", "transitioned", "observed", "cleaned"}[i]}, Status: "complete", Observations: []audit.Observation{}}
	}
	e.Prepared.Observations = prepared.Observations
	e.Observed.Observations = observed.Observations
	if cleanup() != nil {
		e.Cleanup.Status = "error"
	}
	b, err := json.Marshal(e)
	if err != nil {
		return report, ErrCommand
	}
	if err := safefile.WritePrivate(workdir, "evidence.json", b); err != nil {
		return report, ErrJournal
	}
	if ctx.Err() != nil {
		return report, ErrCommand
	}
	return audit.Evaluate(e)
}

func RecoverExecutable(ctx context.Context, executable, workdir string, c audit.Contract) error {
	if c.Validate() != nil {
		return audit.ErrInvalid
	}
	s, err := OpenStore(workdir)
	if err != nil {
		return err
	}
	defer func() { _ = s.Close() }()
	j, err := s.Read()
	if err != nil {
		return ErrJournal
	}
	identity, err := executableIdentity(executable)
	fingerprint, _ := c.Fingerprint()
	if err != nil || j.Contract != fingerprint || j.Endpoint != executable || j.Engine != identity {
		return ErrJournal
	}
	for _, operation := range []string{"cleanup", "reconcile"} {
		id, err := probe.ID()
		if err != nil {
			return ErrCommand
		}
		r, err := invoke(ctx, executable, Request{ProtocolVersion, id, j.Token, operation, c})
		if err != nil {
			return err
		}
		if operation == "reconcile" && r.Allocations != 0 {
			return ErrCommand
		}
	}
	j.Phase = "cleaned"
	return s.Write(j)
}
