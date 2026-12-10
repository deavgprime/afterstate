// Package cli provides the command-line entry point and stable diagnostics.
package cli

import (
	"context"
	"flag"
	"fmt"
	"github.com/deavgprime/afterstate/audit"
	"io"
	"os"
)

func output(w io.Writer, r audit.Report, format string) error {
	switch format {
	case "json":
		return audit.WriteJSON(w, r)
	case "junit":
		return audit.WriteJUnit(w, r)
	case "sarif":
		return audit.WriteSARIF(w, r)
	}
	return audit.ErrInvalid
}
func Run(ctx context.Context, args []string, in io.Reader, out, diagnostics io.Writer) int {
	if len(args) == 0 {
		_, _ = fmt.Fprintln(diagnostics, "usage: afterstate evaluate|evaluate-clone|evaluate-application|docker|adapter|recover|version")
		return 2
	}
	if args[0] == "version" {
		if len(args) != 1 {
			return 2
		}
		_, err := fmt.Fprintln(out, "afterstate "+audit.ToolVersion)
		if err != nil {
			return 2
		}
		return 0
	}
	if args[0] == "evaluate-application" {
		return application(args[1:], in, out, diagnostics)
	}
	if args[0] != "evaluate" && args[0] != "evaluate-clone" {
		return operational(ctx, args, in, out, diagnostics)
	}
	f := flag.NewFlagSet("evaluate", flag.ContinueOnError)
	f.SetOutput(io.Discard)
	path := f.String("input", "-", "evidence JSON path, or - for stdin")
	format := f.String("format", "json", "json, junit or sarif")
	if f.Parse(args[1:]) != nil || f.NArg() != 0 {
		_, _ = fmt.Fprintln(diagnostics, "invalid command options")
		return 2
	}
	if *path != "-" {
		file, err := os.Open(*path)
		if err != nil {
			_, _ = fmt.Fprintln(diagnostics, "evidence input unavailable")
			return 2
		}
		defer func() { _ = file.Close() }()
		in = file
	}
	if args[0] == "evaluate-clone" {
		e, err := audit.DecodeCloneEvidence(in)
		if err != nil {
			_, _ = fmt.Fprintln(diagnostics, "invalid clone evidence")
			return 2
		}
		r, err := audit.EvaluateClone(e)
		if err != nil {
			_, _ = fmt.Fprintln(diagnostics, "invalid clone evidence")
			return 2
		}
		switch *format {
		case "json":
			err = audit.WriteCloneJSON(out, r)
		case "junit":
			err = audit.WriteCloneJUnit(out, r)
		case "sarif":
			err = audit.WriteCloneSARIF(out, r)
		default:
			err = audit.ErrInvalid
		}
		if err != nil {
			_, _ = fmt.Fprintln(diagnostics, "report output failed")
			return 2
		}
		return r.ExitCode
	}
	e, err := audit.DecodeEvidence(in)
	if err != nil {
		_, _ = fmt.Fprintln(diagnostics, "invalid evidence document")
		return 2
	}
	r, err := audit.Evaluate(e)
	if err != nil {
		_, _ = fmt.Fprintln(diagnostics, "invalid evidence document")
		return 2
	}
	if output(out, r, *format) != nil {
		_, _ = fmt.Fprintln(diagnostics, "report output failed")
		return 2
	}
	return r.ExitCode
}
