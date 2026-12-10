package cli

import (
	"flag"
	"fmt"
	"io"
	"os"

	"github.com/deavgprime/afterstate/audit"
)

func application(args []string, in io.Reader, out, diagnostics io.Writer) int {
	f := flag.NewFlagSet("evaluate-application", flag.ContinueOnError)
	f.SetOutput(io.Discard)
	path := f.String("input", "-", "evidence JSON path, or - for stdin")
	format := f.String("format", "json", "json, junit or sarif")
	if f.Parse(args) != nil || f.NArg() != 0 {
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
	evidence, err := audit.DecodeApplicationEvidence(in)
	if err != nil {
		_, _ = fmt.Fprintln(diagnostics, "invalid application evidence")
		return 2
	}
	report, err := audit.EvaluateApplication(evidence)
	if err != nil {
		_, _ = fmt.Fprintln(diagnostics, "invalid application evidence")
		return 2
	}
	switch *format {
	case "json":
		err = audit.WriteApplicationJSON(out, report)
	case "junit":
		err = audit.WriteApplicationJUnit(out, report)
	case "sarif":
		err = audit.WriteApplicationSARIF(out, report)
	default:
		err = audit.ErrInvalid
	}
	if err != nil {
		_, _ = fmt.Fprintln(diagnostics, "report output failed")
		return 2
	}
	return report.ExitCode
}
