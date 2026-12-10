package cli

import (
	"bytes"
	"context"
	"encoding/json"
	"os"
	"strings"
	"testing"

	"github.com/deavgprime/afterstate/audit"
)

func TestApplicationCLI(t *testing.T) {
	data, err := os.ReadFile("../../examples/evidence/application-removed.json")
	if err != nil {
		t.Fatal(err)
	}
	for state, expected := range map[audit.State]int{audit.Absent: 0, audit.Matching: 1, audit.Broken: 2, audit.Denied: 3} {
		e, err := audit.DecodeApplicationEvidence(bytes.NewReader(data))
		if err != nil {
			t.Fatal(err)
		}
		e.Observed.Observations[0].State = state
		payload, err := json.Marshal(e)
		if err != nil {
			t.Fatal(err)
		}
		for _, format := range []string{"json", "junit", "sarif"} {
			var out, diagnostics bytes.Buffer
			code := Run(context.Background(), []string{"evaluate-application", "--format", format}, bytes.NewReader(payload), &out, &diagnostics)
			if code != expected || out.Len() == 0 || diagnostics.Len() != 0 {
				t.Fatal("application CLI lost the report or outcome")
			}
		}
	}
	for _, options := range [][]string{{"--unknown", "private-canary"}, {"--input", "private-canary"}, {"--format", "private-canary"}, {"private-canary"}, {}} {
		var out, diagnostics bytes.Buffer
		payload := data
		if len(options) == 0 {
			payload = []byte(`{"version":"private-canary"}`)
		}
		code := Run(context.Background(), append([]string{"evaluate-application"}, options...), bytes.NewReader(payload), &out, &diagnostics)
		if code != 2 || strings.Contains(out.String()+diagnostics.String(), "private-canary") {
			t.Fatal("application CLI accepted or disclosed invalid input")
		}
	}
}
