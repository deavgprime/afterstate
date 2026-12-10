//go:build linux

package safefile

import (
	"errors"
	"golang.org/x/sys/unix"
	"os"
	"path/filepath"
	"testing"
)

func TestAnchoredOpen(t *testing.T) {
	root := t.TempDir()
	f, err := Open(root, "marker", unix.O_RDWR|unix.O_CREAT|unix.O_EXCL, 0600)
	if err != nil {
		t.Fatal(err)
	}
	_ = f.Close()
	if _, err := Open(root, "marker", unix.O_RDWR|unix.O_CREAT|unix.O_EXCL, 0600); err == nil {
		t.Fatal("existing object overwritten")
	}
	if err := os.Symlink("marker", filepath.Join(root, "link")); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"link", "../outside", "/etc/passwd"} {
		if f, err := Open(root, name, unix.O_RDONLY, 0); err == nil {
			_ = f.Close()
			t.Fatal("unsafe path accepted")
		}
	}
	parent := t.TempDir()
	if err := os.Symlink(root, filepath.Join(parent, "alias")); err != nil {
		t.Fatal(err)
	}
	if f, err := Open(filepath.Join(parent, "alias"), "marker", unix.O_RDONLY, 0); err == nil {
		_ = f.Close()
		t.Fatal("symlink root accepted")
	}
}

func TestPrivateWriteReplacesLinks(t *testing.T) {
	root := t.TempDir()
	outside := filepath.Join(t.TempDir(), "unrelated")
	if err := os.WriteFile(outside, []byte("preserve"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, filepath.Join(root, "receipt")); err != nil {
		t.Fatal(err)
	}
	if err := WritePrivate(root, "receipt", []byte("new")); err != nil {
		t.Fatal(err)
	}
	b, err := os.ReadFile(outside)
	if err != nil || string(b) != "preserve" {
		t.Fatal("unrelated file changed")
	}
	st, err := os.Lstat(filepath.Join(root, "receipt"))
	if err != nil || !st.Mode().IsRegular() || st.Mode().Perm() != 0600 {
		t.Fatal("unsafe replacement")
	}
	for _, name := range []string{"../outside", "/outside", ".", ""} {
		if WritePrivate(root, name, nil) == nil {
			t.Fatal("unsafe destination accepted")
		}
	}
	alias := filepath.Join(t.TempDir(), "alias")
	if err := os.Symlink(root, alias); err != nil {
		t.Fatal(err)
	}
	if WritePrivate(alias, "receipt", nil) == nil {
		t.Fatal("symlink root accepted")
	}
}
func TestBoundedRegularRead(t *testing.T) {
	root := t.TempDir()
	if err := unix.Mkfifo(filepath.Join(root, "fifo"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := ReadRegular(root, "fifo", 32); err == nil {
		t.Fatal("FIFO accepted")
	}
	if err := os.WriteFile(filepath.Join(root, "large"), make([]byte, 33), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := ReadRegular(root, "large", 32); err == nil {
		t.Fatal("oversized file accepted")
	}
	_, err := Open(filepath.Join(root, "missing"), "marker", unix.O_RDONLY, 0)
	if !errors.Is(err, ErrRootUnavailable) || !errors.Is(err, unix.ENOENT) {
		t.Fatal("missing root confused with missing marker")
	}
}
