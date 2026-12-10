//go:build linux && (amd64 || arm64)

package probe

import (
	"bytes"
	"github.com/deavgprime/afterstate/audit"
	"golang.org/x/sys/unix"
	"os"
	"testing"
)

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
