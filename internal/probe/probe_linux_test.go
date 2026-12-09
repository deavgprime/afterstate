//go:build linux && (amd64 || arm64)

package probe

import (
	"bytes"
	"github.com/deavgprime/afterstate/audit"
	"github.com/deavgprime/afterstate/internal/safefile"
	"golang.org/x/sys/unix"
	"io"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestFileObservationCornerCases(t *testing.T) {
	for _, scenario := range []string{"matching", "append", "truncate", "mutate", "replace", "symlink", "absent", "denied"} {
		t.Run(scenario, func(t *testing.T) {
			root := t.TempDir()
			old := roots["tmp_visible"]
			roots["tmp_visible"] = root
			defer func() { roots["tmp_visible"] = old }()
			m := Manifest{ID: strings.Repeat("a", 32)}
			marker := bytes.Repeat([]byte{1}, 32)
			m.Hash = hash(marker)
			f, err := safefile.Open(root, name(m.ID, "tmp_visible"), unix.O_RDWR|unix.O_CREAT|unix.O_EXCL, 0600)
			if err != nil {
				t.Fatal(err)
			}
			if _, err := f.Write(marker); err != nil {
				t.Fatal(err)
			}
			identity, err := fileID(f)
			if err != nil {
				t.Fatal(err)
			}
			if err := f.Close(); err != nil {
				t.Fatal(err)
			}
			r := Resource{Probe: "tmp_visible", Identity: identity, State: audit.Matching}
			path := filepath.Join(root, name(m.ID, r.Probe))
			want := audit.Matching
			switch scenario {
			case "append":
				err = os.WriteFile(path, append(marker, 2), 0600)
				want = audit.Changed
			case "truncate":
				err = os.Truncate(path, 16)
				want = audit.Changed
			case "mutate":
				marker[0] = 2
				err = os.WriteFile(path, marker, 0600)
				want = audit.Changed
			case "replace":
				err = os.Rename(path, path+"-old")
				if err == nil {
					err = os.WriteFile(path, marker, 0600)
				}
				want = audit.Replaced
			case "symlink":
				err = os.Rename(path, path+"-old")
				if err == nil {
					err = os.Symlink(path+"-old", path)
				}
				want = audit.Replaced
			case "absent":
				err = os.Remove(path)
				want = audit.Absent
			case "denied":
				if os.Geteuid() == 0 {
					t.Skip("root can bypass DAC; denial is covered by injected oracle tests")
				}
				err = os.Chmod(path, 0000)
				want = audit.Denied
			}
			if err != nil {
				t.Fatal(err)
			}
			if state := inspectFile(m, r); state != want {
				t.Fatalf("got %s want %s", state, want)
			}
		})
	}
}

func TestUnlinkedDescriptorIdentity(t *testing.T) {
	f, err := os.CreateTemp(t.TempDir(), "payload")
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = f.Close() }()
	marker := bytes.Repeat([]byte{3}, 32)
	if _, err := f.Write(marker); err != nil {
		t.Fatal(err)
	}
	identity, err := fileID(f)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(f.Name()); err != nil {
		t.Fatal(err)
	}
	dir, err := os.Open("/proc/self")
	if err != nil {
		t.Fatal(err)
	}
	start, _, err := processIdentity(dir)
	_ = dir.Close()
	if err != nil {
		t.Fatal(err)
	}
	m := Manifest{Hash: hash(marker), Helper: Helper{PID: os.Getpid(), Start: start, FD: int(f.Fd()), Identity: identity}}
	if state := inspectHelper(m, "unlinked_fd"); state != audit.Matching {
		t.Fatalf("owned FD state: %s", state)
	}
	m.Helper.Identity.Inode++
	if state := inspectHelper(m, "unlinked_fd"); state != audit.Replaced {
		t.Fatal("wrong FD identity accepted")
	}
	m.Helper.Start = "0"
	if _, dir, err := pinnedHelper(m.Helper); err == nil {
		_ = dir.Close()
		t.Fatal("stale process identity accepted")
	}
}

func TestSocketIndependentOfRecordedProcess(t *testing.T) {
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = listener.Close() }()
	marker := bytes.Repeat([]byte{9}, 32)
	id := strings.Repeat("c", 32)
	done := make(chan struct{})
	go func() {
		defer close(done)
		c, err := listener.Accept()
		if err != nil {
			return
		}
		defer func() { _ = c.Close() }()
		if c.SetDeadline(time.Now().Add(time.Second)) != nil {
			return
		}
		b := make([]byte, 33)
		if _, err := io.ReadFull(c, b); err == nil && string(b) == id+"\n" {
			_, _ = c.Write(marker)
		}
	}()
	m := Manifest{ID: id, Hash: hash(marker), Helper: Helper{PID: 0, Start: "0", Port: listener.Addr().(*net.TCPAddr).Port}}
	m.PIDNS = "different-pid-namespace"
	m.Resources = []Resource{{Probe: "helper_socket", State: audit.Matching}}
	observations := Inspect(m, true)
	if state := observations[0].State; state != audit.Matching {
		t.Fatalf("surviving service reported %s", state)
	}
	<-done
}

func TestQueueObservationRestoresPayloadAndPriority(t *testing.T) {
	marker := bytes.Repeat([]byte{7}, 32)
	for _, restorationFails := range []bool{false, true} {
		queued := append([]byte(nil), marker...)
		receive := func(_ int, output []byte) (int, uint32, error) {
			if queued == nil {
				return 0, 0, unix.EAGAIN
			}
			n := copy(output, queued)
			queued = nil
			return n, 17, nil
		}
		send := func(_ int, payload []byte, priority uint32) error {
			if restorationFails {
				return unix.EIO
			}
			if priority != 17 || !bytes.Equal(payload, marker) {
				t.Fatal("queue observation changed message")
			}
			queued = append([]byte(nil), payload...)
			return nil
		}
		state := inspectQueuePayload(0, Manifest{Hash: hash(marker)}, receive, send)
		if restorationFails && state != audit.Broken {
			t.Fatal("failed restoration produced a verdict")
		}
		if !restorationFails {
			if state != audit.Matching || !bytes.Equal(queued, marker) {
				t.Fatal("queue observation did not preserve message")
			}
			if inspectQueuePayload(0, Manifest{Hash: hash(marker)}, receive, send) != audit.Matching {
				t.Fatal("repeat observation changed result")
			}
		}
	}
}
