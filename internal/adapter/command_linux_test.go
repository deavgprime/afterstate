//go:build linux

package adapter

import (
	"context"
	"golang.org/x/sys/unix"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestCommandContainment(t *testing.T) {
	for _, script := range []string{"sleep 60 & printf ok", "sleep 60", "while :; do printf x; done", "while :; do printf x >&2; done"} {
		t.Run(script, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 100*time.Millisecond)
			defer cancel()
			start := time.Now()
			_, _ = Command(ctx, "/bin/sh", []string{"-c", script}, []byte(strings.Repeat("x", 1<<20)))
			if time.Since(start) > 3*time.Second {
				t.Fatal("command exceeded cleanup bound")
			}
		})
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	b, err := Command(ctx, "/bin/sh", []string{"-c", "printf ok"}, nil)
	if err != nil || string(b) != "ok" {
		t.Fatal("normal command failed")
	}
	if _, err := Command(ctx, "/bin/sh", []string{"-c", "exit 7"}, nil); err == nil {
		t.Fatal("failure accepted")
	}
	if _, err := Command(ctx, "/missing-executable", nil, nil); err == nil {
		t.Fatal("missing executable accepted")
	}
	if _, err := Command(ctx, "/bin/sh", nil, make([]byte, outputLimit+1)); err == nil {
		t.Fatal("oversize request accepted")
	}
}

func TestOutputBound(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	if _, err := Command(ctx, "/bin/sh", []string{"-c", "head -c 1048577 /dev/zero"}, nil); err == nil {
		t.Fatal("oversize successful output accepted")
	}
}

func TestJournal(t *testing.T) {
	root := filepath.Join(t.TempDir(), "private")
	s, err := OpenStore(root)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = s.Close() }()
	if _, err := OpenStore(root); err == nil {
		t.Fatal("concurrent store accepted")
	}
	j := Journal{Version: "afterstate/journal/v1", Token: strings.Repeat("a", 32), Endpoint: "unix:///var/run/docker.sock", Engine: "synthetic", Phase: "intent", Containers: []string{}, Volumes: []string{}}
	if err := s.Write(j); err != nil {
		t.Fatal(err)
	}
	got, err := s.Read()
	if err != nil || got.Token != j.Token {
		t.Fatal("journal roundtrip failed")
	}
	info, err := os.Stat(filepath.Join(root, "journal.json"))
	if err != nil || info.Mode().Perm() != 0600 {
		t.Fatal("journal not private")
	}
	if err := os.WriteFile(filepath.Join(root, "journal.json"), []byte(`{"version":`), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Read(); err == nil {
		t.Fatal("torn journal accepted")
	}
	link := filepath.Join(t.TempDir(), "link")
	if err := os.Symlink(root, link); err != nil {
		t.Fatal(err)
	}
	if _, err := OpenStore(link); err == nil {
		t.Fatal("symlink store accepted")
	}
	if _, err := OpenStore("relative"); err == nil {
		t.Fatal("relative store accepted")
	}
}

func TestJournalRejectsOpenFIFO(t *testing.T) {
	root := filepath.Join(t.TempDir(), "private")
	store, err := OpenStore(root)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = store.Close() }()
	path := filepath.Join(root, "journal.json")
	if err := unix.Mkfifo(path, 0600); err != nil {
		t.Fatal(err)
	}
	fd, err := unix.Open(path, unix.O_RDWR|unix.O_NONBLOCK, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = unix.Close(fd) }()
	done := make(chan error, 1)
	go func() { _, err := store.Read(); done <- err }()
	select {
	case err := <-done:
		if err == nil {
			t.Fatal("FIFO journal accepted")
		}
	case <-time.After(time.Second):
		t.Fatal("journal read blocked on FIFO")
	}
}
