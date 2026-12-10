//go:build linux && (amd64 || arm64)

package cli

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"github.com/deavgprime/afterstate/internal/adapter"
	"github.com/deavgprime/afterstate/internal/probe"
	"github.com/deavgprime/afterstate/internal/safefile"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"
)

func operational(ctx context.Context, args []string, in io.Reader, out, diagnostics io.Writer) int {
	if strings.HasPrefix(args[0], "guest-") {
		if len(args) != 1 {
			return 2
		}
		if args[0] == "guest-hold" {
			if probe.Hold(in) != nil {
				return 2
			}
			return 0
		}
		if args[0] == "guest-prepare" {
			id, err := safefile.ReadRegular("/afterstate", "owner", 32)
			if err != nil {
				return 2
			}
			m, err := probe.Prepare(string(id))
			if err != nil {
				return 2
			}
			if json.NewEncoder(out).Encode(m) != nil {
				return 2
			}
			return 0
		}
		m, err := probe.Load()
		if err != nil {
			return 2
		}
		switch args[0] {
		case "guest-observe", "guest-observe-recreated":
			if json.NewEncoder(out).Encode(probe.Inspect(m, args[0] == "guest-observe-recreated")) != nil {
				return 2
			}
			return 0
		case "guest-reset-visible", "guest-reset-files":
			if probe.FixtureReset(m, args[0] == "guest-reset-files", true) != nil {
				return 2
			}
			return 0
		default:
			return 2
		}
	}
	if args[0] != "docker" && args[0] != "adapter" && args[0] != "recover" {
		_, _ = fmt.Fprintln(diagnostics, "unsupported command")
		return 2
	}
	f := flag.NewFlagSet(args[0], flag.ContinueOnError)
	f.SetOutput(io.Discard)
	endpoint := f.String("endpoint", "unix:///var/run/docker.sock", "explicit local Docker endpoint")
	workdir := f.String("workdir", "", "private recovery directory")
	mode := f.String("mode", "noop", "noop, visible, files, resume or recreate")
	contract := f.String("contract", "", "contract JSON path")
	format := f.String("format", "json", "json, junit or sarif")
	disposable := f.Bool("disposable", false, "acknowledge tool-owned disposable environments")
	persistent := f.Bool("persistent", false, "include a tool-owned persistent volume")
	executable := f.String("adapter", "", "absolute executable adapter path")
	if f.Parse(args[1:]) != nil || f.NArg() != 0 || *workdir == "" || !*disposable {
		_, _ = fmt.Fprintln(diagnostics, "private workdir and disposable acknowledgement required")
		return 2
	}
	path, err := filepath.Abs(*workdir)
	if err != nil {
		return 2
	}
	bounded, cancel := context.WithTimeout(ctx, 5*time.Minute)
	defer cancel()
	if args[0] == "adapter" || *executable != "" {
		b, err := safefile.ReadRegular(filepath.Dir(*contract), filepath.Base(*contract), 1<<20)
		if err != nil {
			_, _ = fmt.Fprintln(diagnostics, "contract input unavailable")
			return 2
		}
		c, err := adapter.ContractFromFile(b)
		if err != nil {
			return 2
		}
		if args[0] == "recover" {
			if adapter.RecoverExecutable(bounded, *executable, path, c) != nil {
				_, _ = fmt.Fprintln(diagnostics, "adapter recovery incomplete")
				return 2
			}
			if _, err := fmt.Fprintln(out, `{"recovery":"complete"}`); err != nil {
				return 2
			}
			return 0
		}
		r, err := adapter.RunExecutable(bounded, *executable, path, c)
		if errors.Is(err, adapter.ErrUnsupported) {
			_, _ = fmt.Fprintln(diagnostics, "required adapter capability unavailable")
			return 3
		}
		if err != nil {
			_, _ = fmt.Fprintln(diagnostics, "adapter execution failed; private recovery state retained")
			return 2
		}
		if output(out, r, *format) != nil {
			return 2
		}
		return r.ExitCode
	}
	if args[0] == "recover" {
		d, err := adapter.NewDocker(bounded, *endpoint, path)
		if err != nil {
			_, _ = fmt.Fprintln(diagnostics, "recovery journal or engine unavailable")
			return 2
		}
		defer func() { _ = d.Close() }()
		if d.Recover(bounded) != nil {
			_, _ = fmt.Fprintln(diagnostics, "owned cleanup incomplete")
			return 2
		}
		if _, err := fmt.Fprintln(out, `{"recovery":"complete"}`); err != nil {
			return 2
		}
		return 0
	}
	b, err := safefile.ReadRegular(filepath.Dir(*contract), filepath.Base(*contract), 1<<20)
	if err != nil {
		_, _ = fmt.Fprintln(diagnostics, "contract input unavailable")
		return 2
	}
	c, err := adapter.ContractFromFile(b)
	if err != nil {
		_, _ = fmt.Fprintln(diagnostics, "invalid contract")
		return 2
	}
	binary, err := os.Executable()
	if err != nil {
		return 2
	}
	r, err := adapter.RunDocker(bounded, adapter.RunConfig{Endpoint: *endpoint, Workdir: path, Binary: binary, Mode: *mode, Contract: c, Persistent: *persistent})
	if err != nil {
		_, _ = fmt.Fprintln(diagnostics, "audit execution failed; use the private journal for recovery")
		return 2
	}
	if output(out, r, *format) != nil {
		_, _ = fmt.Fprintln(diagnostics, "report output failed")
		return 2
	}
	return r.ExitCode
}
