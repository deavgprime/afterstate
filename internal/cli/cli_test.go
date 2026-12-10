package cli

import (
	"bytes"
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestCLIExamples(t *testing.T) {
	for _, name := range []string{"reset-clean.json", "clone-distinct.json"} {
		data, err := os.ReadFile(filepath.Join("..", "..", "examples", "evidence", name))
		if err != nil {
			t.Fatal(err)
		}
		command := "evaluate"
		if strings.HasPrefix(name, "clone") {
			command = "evaluate-clone"
		}
		for _, format := range []string{"json", "junit", "sarif"} {
			var stdout, stderr bytes.Buffer
			code := Run(context.Background(), []string{command, "--format", format}, bytes.NewReader(data), &stdout, &stderr)
			if code != 0 || stdout.Len() == 0 || stderr.Len() != 0 {
				t.Fatal("valid CLI example failed")
			}
			if format != "junit" && !json.Valid(stdout.Bytes()) {
				t.Fatal("invalid JSON format")
			}
		}
	}
}

func TestCLIPrivacyAndErrors(t *testing.T) {
	for _, args := range [][]string{{}, {"evaluate", "--unknown", "confidential-value"}, {"evaluate", "--input", "confidential-value"}, {"evaluate", "--format", "unsupported"}, {"evaluate-clone"}, {"not-a-command"}} {
		var stdout, stderr bytes.Buffer
		code := Run(context.Background(), args, strings.NewReader(`{"private":"confidential-value"}`), &stdout, &stderr)
		if code == 0 || strings.Contains(stdout.String()+stderr.String(), "confidential-value") {
			t.Fatal("invalid command accepted or disclosed input")
		}
	}
	var b bytes.Buffer
	if Run(context.Background(), []string{"version"}, strings.NewReader(""), &b, &b) != 0 || !strings.HasPrefix(b.String(), "afterstate ") {
		t.Fatal("version command failed")
	}
}
