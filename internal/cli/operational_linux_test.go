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
	for _, tc := range []struct {
		name string
		out  io.Writer
		code int
	}{{"complete", io.Discard, 0}, {"failed-output", failedWriter{}, 2}} {
		code := Run(context.Background(), []string{"recover", "--disposable", "--endpoint", "unix:///synthetic.sock", "--workdir", filepath.Join(root, tc.name)}, strings.NewReader(""), tc.out, io.Discard)
		if code != tc.code {
			t.Fatalf("%s returned %d, want %d", tc.name, code, tc.code)
		}
	}
}
