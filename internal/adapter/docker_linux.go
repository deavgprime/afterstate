//go:build linux

package adapter

import (
	"bytes"
	"context"
	"encoding/json"
	"github.com/deavgprime/afterstate/audit"
	"github.com/deavgprime/afterstate/internal/probe"
	"github.com/deavgprime/afterstate/internal/safefile"
	"io"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"
)

const DefaultImage = "python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"

type Docker struct {
	Endpoint string
	store    *Store
	journal  Journal
}

type RunConfig struct {
	Endpoint, Workdir, Binary, Mode string
	Contract                        audit.Contract
	Persistent                      bool
}

func localEndpoint(endpoint string) bool {
	u, err := url.Parse(endpoint)
	return err == nil && u.Scheme == "unix" && u.Host == "" && u.RawQuery == "" && u.Fragment == "" && filepath.IsAbs(u.Path) && u.Path == filepath.Clean(u.Path)
}

func (d *Docker) call(ctx context.Context, args ...string) ([]byte, error) {
	bounded, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	return Command(bounded, "docker", append([]string{"--host", d.Endpoint}, args...), nil)
}

func NewDocker(ctx context.Context, endpoint, workdir string) (*Docker, error) {
	if !localEndpoint(endpoint) {
		return nil, ErrCommand
	}
	s, err := OpenStore(workdir)
	if err != nil {
		return nil, err
	}
	d := &Docker{Endpoint: endpoint, store: s}
	b, err := d.call(ctx, "info", "--format", "{{.ID}}")
	if err != nil {
		_ = s.Close()
		return nil, err
	}
	engine := strings.TrimSpace(string(b))
	if engine == "" || len(engine) > 256 {
		_ = s.Close()
		return nil, ErrCommand
	}
	j, err := s.Read()
	if err == nil {
		if j.Endpoint != endpoint || j.Engine != engine {
			_ = s.Close()
			return nil, ErrJournal
		}
		d.journal = j
		return d, nil
	}
	if !os.IsNotExist(err) {
		_ = s.Close()
		return nil, ErrJournal
	}
	token, err := probe.ID()
	if err != nil {
		_ = s.Close()
		return nil, ErrJournal
	}
	d.journal = Journal{Version: "afterstate/journal/v1", Token: token, Endpoint: endpoint, Engine: engine, Phase: "intent", Containers: []string{}, Volumes: []string{}}
	if err := s.Write(d.journal); err != nil {
		_ = s.Close()
		return nil, err
	}
	return d, nil
}

func (d *Docker) Close() error { return d.store.Close() }

func (d *Docker) owned(ctx context.Context, kind, id string) bool {
	if kind == "container" && !validHex(id, 64) {
		return false
	}
	if kind == "volume" && id != "afterstate-"+d.journal.Token {
		return false
	}
	format := `{{index .Labels "io.afterstate.owner"}}`
	if kind == "container" {
		format = `{{index .Config.Labels "io.afterstate.owner"}}`
	}
	b, err := d.call(ctx, kind, "inspect", "--format", format, id)
	return err == nil && strings.TrimSpace(string(b)) == d.journal.Token
}

func (d *Docker) discover(ctx context.Context, kind string) ([]string, error) {
	args := []string{"container", "ls", "-aq", "--no-trunc", "--filter", "label=io.afterstate.owner=" + d.journal.Token}
	if kind == "volume" {
		args = []string{"volume", "ls", "-q", "--filter", "label=io.afterstate.owner=" + d.journal.Token}
	}
	b, err := d.call(ctx, args...)
	if err != nil {
		return nil, err
	}
	ids := strings.Fields(string(b))
	if len(ids) > 16 {
		return nil, ErrCommand
	}
	for _, id := range ids {
		if !d.owned(ctx, kind, id) {
			return nil, ErrCommand
		}
	}
	return ids, nil
}

// Recover reconciles the durable ownership intent even if creation returned no ID.
func (d *Docker) Recover(ctx context.Context) error {
	if !validHex(d.journal.Token, 32) {
		return ErrJournal
	}
	for _, kind := range []string{"container", "volume"} {
		ids, err := d.discover(ctx, kind)
		if err != nil {
			return err
		}
		for _, id := range ids {
			args := []string{kind, "rm"}
			if kind == "container" {
				args = append(args, "-f")
			}
			args = append(args, id)
			if _, err := d.call(ctx, args...); err != nil {
				return err
			}
		}
		remaining, err := d.discover(ctx, kind)
		if err != nil || len(remaining) != 0 {
			return ErrCommand
		}
	}
	d.journal.Phase = "cleaned"
	return d.store.Write(d.journal)
}

func (d *Docker) create(ctx context.Context, role string, persistent bool) (string, error) {
	if !slices.Contains([]string{"source", "destination"}, role) {
		return "", ErrCommand
	}
	d.journal.Phase = "allocating-" + role
	if err := d.store.Write(d.journal); err != nil {
		return "", err
	}
	name := "afterstate-" + d.journal.Token + "-" + role
	args := []string{"create", "--name", name, "--label", "io.afterstate.owner=" + d.journal.Token, "--label", "io.afterstate.role=" + role, "--network", "none", "--ipc", "private", "--memory", "256m", "--cpus", "1", "--pids-limit", "128"}
	if persistent {
		volume := "afterstate-" + d.journal.Token
		if len(d.journal.Volumes) == 0 {
			if _, err := d.call(ctx, "volume", "create", "--label", "io.afterstate.owner="+d.journal.Token, volume); err != nil {
				return "", err
			}
			d.journal.Volumes = append(d.journal.Volumes, volume)
			if err := d.store.Write(d.journal); err != nil {
				return "", err
			}
		}
		if !d.owned(ctx, "volume", volume) {
			return "", ErrCommand
		}
		args = append(args, "--mount", "type=volume,source="+volume+",destination=/persistent")
	}
	args = append(args, DefaultImage, "sleep", "infinity")
	b, err := d.call(ctx, args...)
	if err != nil {
		return "", err
	}
	id := strings.TrimSpace(string(b))
	if !validHex(id, 64) || !d.owned(ctx, "container", id) {
		return "", ErrCommand
	}
	d.journal.Containers = append(d.journal.Containers, id)
	if err := d.store.Write(d.journal); err != nil {
		return "", err
	}
	if _, err := d.call(ctx, "start", id); err != nil {
		return "", err
	}
	return id, nil
}

func (d *Docker) install(ctx context.Context, id, binary string, manifest []byte) error {
	if !filepath.IsAbs(binary) {
		return ErrCommand
	}
	if _, err := d.call(ctx, "exec", id, "mkdir", "-m", "700", "/afterstate"); err != nil {
		return err
	}
	// Establish the declared cache observation root in each fresh destination.
	// A missing root is not sufficient evidence that an owned marker is absent.
	if _, err := d.call(ctx, "exec", id, "mkdir", "-p", "/root/.cache"); err != nil {
		return err
	}
	if _, err := d.call(ctx, "cp", binary, id+":/afterstate/bin"); err != nil {
		return err
	}
	for filename, data := range map[string][]byte{"owner": []byte(d.journal.Token), "manifest.json": manifest} {
		if len(data) == 0 {
			continue
		}
		p := filepath.Join(d.store.root, filename)
		if err := safefile.WritePrivate(d.store.root, filename, data); err != nil {
			return ErrJournal
		}
		if _, err := d.call(ctx, "cp", p, id+":/afterstate/"+filename); err != nil {
			return err
		}
	}
	return nil
}

func (d *Docker) guest(ctx context.Context, id, operation string) ([]byte, error) {
	return d.call(ctx, "exec", id, "/afterstate/bin", operation)
}

func RunDocker(ctx context.Context, c RunConfig) (report audit.Report, runErr error) {
	if err := c.Contract.Validate(); err != nil {
		return report, err
	}
	if !slices.Contains([]string{"noop", "visible", "files", "resume", "recreate"}, c.Mode) {
		return report, ErrCommand
	}
	op := audit.Reset
	if c.Mode == "resume" {
		op = audit.Resume
	}
	if c.Mode == "recreate" {
		op = audit.Recreate
	}
	if c.Contract.Operation != op {
		return report, audit.ErrInvalid
	}
	d, err := NewDocker(ctx, c.Endpoint, c.Workdir)
	if err != nil {
		return report, err
	}
	defer func() { _ = d.Close() }()
	if d.journal.Phase != "intent" {
		return report, ErrJournal
	}
	defer func() {
		if ctx.Err() != nil {
			d.journal.Interrupted = true
			if err := d.store.Write(d.journal); err != nil {
				runErr = ErrJournal
			}
		}
		if d.journal.Phase == "cleaned" {
			return
		}
		cleanup, cancel := context.WithTimeout(context.Background(), 60*time.Second)
		defer cancel()
		if err := d.Recover(cleanup); err != nil {
			runErr = ErrCommand
		}
	}()
	source, err := d.create(ctx, "source", c.Persistent)
	if err != nil {
		return report, err
	}
	if err := d.install(ctx, source, c.Binary, nil); err != nil {
		return report, err
	}
	manifest, err := d.guest(ctx, source, "guest-prepare")
	if err != nil {
		return report, err
	}
	prepared, err := d.guest(ctx, source, "guest-observe")
	if err != nil {
		return report, err
	}
	destination := source
	switch c.Mode {
	case "visible", "files":
		if _, err := d.guest(ctx, source, "guest-reset-"+c.Mode); err != nil {
			return report, err
		}
	case "resume":
		if _, err := d.call(ctx, "pause", source); err != nil {
			return report, err
		}
		if _, err := d.call(ctx, "unpause", source); err != nil {
			return report, err
		}
	case "recreate":
		// Allocate while the source namespaces still exist, preventing inode reuse
		// from making distinct namespaces observationally ambiguous.
		destination, err = d.create(ctx, "destination", c.Persistent)
		if err != nil {
			return report, err
		}
		if err := d.install(ctx, destination, c.Binary, manifest); err != nil {
			return report, err
		}
		if _, err := d.call(ctx, "stop", "--time", "1", source); err != nil {
			return report, err
		}
	}
	command := "guest-observe"
	if c.Mode == "recreate" {
		command = "guest-observe-recreated"
	}
	observed, err := d.guest(ctx, destination, command)
	if err != nil {
		return report, err
	}
	before, err := decodeGuestObservations(prepared)
	if err != nil {
		return report, ErrCommand
	}
	after, err := decodeGuestObservations(observed)
	if err != nil {
		return report, ErrCommand
	}
	fingerprint, _ := c.Contract.Fingerprint()
	attempt, err := probe.ID()
	if err != nil {
		return report, ErrCommand
	}
	src, err := probe.ID()
	if err != nil {
		return report, ErrCommand
	}
	dst := src
	if op == audit.Recreate {
		dst, err = probe.ID()
		if err != nil {
			return report, ErrCommand
		}
	}
	e := audit.Evidence{Version: audit.Version, Contract: c.Contract, Source: src, Destination: dst}
	for i, r := range []*audit.Receipt{&e.Prepared, &e.Transition, &e.Observed, &e.Cleanup} {
		generation := dst
		if i == 0 {
			generation = src
		}
		*r = audit.Receipt{Binding: audit.Binding{Session: d.journal.Token, Attempt: attempt, Contract: fingerprint, Generation: generation, Sequence: i + 1, Phase: []string{"prepared", "transitioned", "observed", "cleaned"}[i]}, Status: "complete", Observations: []audit.Observation{}}
	}
	e.Prepared.Observations = before
	e.Observed.Observations = after
	cleanup, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	err = d.Recover(cleanup)
	cancel()
	if err != nil {
		e.Cleanup.Status = "error"
	}
	b, err := json.Marshal(e)
	if err != nil {
		return report, ErrCommand
	}
	if err := safefile.WritePrivate(d.store.root, "evidence.json", b); err != nil {
		return report, ErrJournal
	}
	if ctx.Err() != nil {
		return report, ErrCommand
	}
	return audit.Evaluate(e)
}

func decodeGuestObservations(data []byte) ([]audit.Observation, error) {
	var response struct {
		Observations []audit.Observation `json:"observations"`
	}
	input := io.MultiReader(strings.NewReader(`{"observations":`), bytes.NewReader(data), strings.NewReader("}"))
	if audit.DecodeStrict(input, &response) != nil {
		return nil, ErrCommand
	}
	return response.Observations, nil
}
