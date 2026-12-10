//go:build linux && (amd64 || arm64)

package cli

import (
	"context"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

type failedWriter struct{}

func (failedWriter) Write([]byte) (int, error) { return 0, errors.New("output unavailable") }

func TestRecoveryOutputFailure(t *testing.T) {
	root := t.TempDir()
	script := `#!/bin/sh
shift 2
case "$1 $2" in
 "info --format") printf synthetic-engine ;;
 "container ls"|"volume ls") ;;
 *) exit 7 ;;
esac
`
	if err := os.WriteFile(filepath.Join(root, "docker"), []byte(script), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", root+":"+os.Getenv("PATH"))
	code := Run(context.Background(), []string{"recover", "--disposable", "--endpoint", "unix:///synthetic.sock", "--workdir", filepath.Join(root, "private")}, strings.NewReader(""), failedWriter{}, io.Discard)
	if code != 2 {
		t.Fatalf("output failure returned %d, want 2", code)
	}
}
