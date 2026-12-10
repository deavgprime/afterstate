//go:build linux && (amd64 || arm64)

package probe

import (
	"bytes"
	"github.com/deavgprime/afterstate/audit"
	"io"
	"net"
	"os"
	"strings"
	"testing"
	"time"
)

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
	m.NetNS, err = os.Readlink("/proc/self/ns/net")
	if err != nil {
		t.Fatal(err)
	}
	m.Resources = []Resource{{Probe: "helper_socket", State: audit.Matching}}
	observations := Inspect(m, true)
	if state := observations[0].State; state != audit.Matching {
		t.Fatalf("surviving service reported %s", state)
	}
	<-done
}

func TestNamespaceReplacementDoesNotProveRemoval(t *testing.T) {
	for _, p := range []audit.Probe{"sysv_shm", "posix_mqueue", "unlinked_fd", "helper_socket"} {
		for _, recreated := range []bool{false, true} {
			m := Manifest{ID: strings.Repeat("c", 32), IPC: "different-ipc", PIDNS: "different-pid", NetNS: "different-net", Resources: []Resource{{Probe: p, State: audit.Matching}}}
			want := audit.Replaced
			if recreated {
				want = audit.Absent
			}
			got := Inspect(m, recreated)
			if len(got) != 1 || got[0].State != want {
				t.Fatalf("probe=%s recreated=%v: got %v, want %s", p, recreated, got, want)
			}
		}
	}
}
