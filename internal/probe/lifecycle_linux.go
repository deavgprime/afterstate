//go:build linux && (amd64 || arm64)

package probe

import (
	"bytes"
	"crypto/rand"
	"encoding/json"
	"github.com/deavgprime/afterstate/audit"
	"github.com/deavgprime/afterstate/internal/safefile"
	"golang.org/x/sys/unix"
	"io"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"
)

func saveManifest(m Manifest) error {
	b, err := json.Marshal(m)
	if err != nil {
		return err
	}
	return safefile.WritePrivate("/afterstate", "manifest.json", b)
}

func Prepare(id string) (Manifest, error) {
	if err := authorized(id); err != nil {
		return Manifest{}, err
	}
	marker := make([]byte, 32)
	if _, err := rand.Read(marker); err != nil {
		return Manifest{}, err
	}
	m := Manifest{Version: audit.Version, ID: id, Hash: hash(marker), Resources: []Resource{}, Shmid: -1}
	var err error
	m.IPC, err = os.Readlink("/proc/self/ns/ipc")
	if err != nil {
		return m, ErrGuest
	}
	m.PIDNS, err = os.Readlink("/proc/self/ns/pid")
	if err != nil {
		return m, ErrGuest
	}
	m.NetNS, err = os.Readlink("/proc/self/ns/net")
	if err != nil {
		return m, ErrGuest
	}
	if err := os.MkdirAll("/root/.cache", 0700); err != nil {
		return m, ErrGuest
	}
	for _, p := range audit.ProbeIDs() {
		root, ok := roots[p]
		if !ok {
			continue
		}
		if p == "persistent_file" {
			if _, err := os.Stat(root); os.IsNotExist(err) {
				continue
			}
		}
		r := Resource{Probe: p, State: audit.Matching}
		f, err := safefile.Open(root, name(id, p), unix.O_RDWR|unix.O_CREAT|unix.O_EXCL, 0600)
		if err == nil {
			_, err = f.Write(marker)
			if err == nil {
				r.Identity, err = fileID(f)
			}
			closeErr := f.Close()
			if err == nil {
				err = closeErr
			}
		}
		if err != nil {
			r.State = classifyError(err)
		}
		m.Resources = append(m.Resources, r)
		if err := saveManifest(m); err != nil {
			return m, ErrGuest
		}
	}
	r := Resource{Probe: "sysv_shm", State: audit.Matching}
	m.Shmid, err = unix.SysvShmGet(unix.IPC_PRIVATE, 32, unix.IPC_CREAT|0600)
	if err == nil {
		var data []byte
		data, err = unix.SysvShmAttach(m.Shmid, 0, 0)
		if err == nil {
			copy(data, marker)
			err = unix.SysvShmDetach(data)
		}
		var meta unix.SysvShmDesc
		if err == nil {
			_, err = unix.SysvShmCtl(m.Shmid, unix.IPC_STAT, &meta)
			m.ShmCreated = int(meta.Ctime)
			m.ShmSequence = int(meta.Perm.Seq)
		}
	}
	if err != nil {
		r.State = classifyError(err)
	}
	m.Resources = append(m.Resources, r)
	if err := saveManifest(m); err != nil {
		return m, ErrGuest
	}
	r = Resource{Probe: "posix_mqueue", State: audit.Matching}
	fd, err := mqOpen(id, unix.O_RDWR|unix.O_CREAT|unix.O_EXCL|unix.O_NONBLOCK)
	if err == nil {
		f := os.NewFile(uintptr(fd), "owned-queue")
		var st unix.Stat_t
		err = unix.Fstat(fd, &st)
		r.Identity = FileIdentity{Device: st.Dev, Inode: st.Ino}
		if err == nil {
			err = mqSend(fd, marker, 0)
		}
		_ = f.Close()
	}
	if err != nil {
		r.State = classifyError(err)
	}
	m.Resources = append(m.Resources, r)
	if err := saveManifest(m); err != nil {
		return m, ErrGuest
	}
	m.Helper, err = launchHelper(id, marker)
	state := audit.Matching
	if err != nil {
		state = classifyError(err)
	}
	m.Resources = append(m.Resources, Resource{Probe: "unlinked_fd", State: state}, Resource{Probe: "helper_socket", State: state})
	if err := saveManifest(m); err != nil {
		return m, ErrGuest
	}
	return m, nil
}

func Load() (Manifest, error) {
	var m Manifest
	b, err := safefile.ReadRegular("/afterstate", "manifest.json", 65536)
	if err != nil || len(b) > 65536 {
		return m, ErrGuest
	}
	if err := json.Unmarshal(b, &m); err != nil {
		return m, ErrGuest
	}
	if err := authorized(m.ID); err != nil {
		return m, err
	}
	if m.Version != audit.Version || len(m.Hash) != 64 || len(m.Resources) > len(audit.ProbeIDs()) {
		return m, ErrGuest
	}
	return m, nil
}

func Inspect(m Manifest, recreated bool) []audit.Observation {
	result := []audit.Observation{}
	ipc, ipcErr := os.Readlink("/proc/self/ns/ipc")
	pidns, pidErr := os.Readlink("/proc/self/ns/pid")
	netns, netErr := os.Readlink("/proc/self/ns/net")
	for _, r := range m.Resources {
		state := r.State
		if state == audit.Matching {
			switch r.Probe {
			case "sysv_shm":
				if ipcErr != nil {
					state = audit.Broken
				} else if ipc != m.IPC {
					if recreated {
						state = audit.Absent
					} else {
						state = audit.Replaced
					}
				} else {
					state = inspectShm(m)
				}
			case "posix_mqueue":
				if ipcErr != nil {
					state = audit.Broken
				} else if ipc != m.IPC {
					state = audit.Replaced
					if recreated {
						state = audit.Absent
					}
				} else {
					state = inspectQueue(m, r)
				}
			case "helper_socket":
				if netErr != nil {
					state = audit.Broken
				} else if netns != m.NetNS {
					state = audit.Replaced
					if recreated {
						state = audit.Absent
					}
				} else {
					state = inspectHelper(m, r.Probe)
				}
			case "unlinked_fd":
				if pidErr != nil {
					state = audit.Broken
				} else if pidns != m.PIDNS {
					if recreated {
						state = audit.Absent
					} else {
						state = audit.Replaced
					}
				} else {
					state = inspectHelper(m, r.Probe)
				}
			default:
				state = inspectFile(m, r)
			}
		}
		result = append(result, audit.Observation{Probe: r.Probe, State: state})
	}
	return result
}

type holdInput struct {
	ID     string `json:"id"`
	Marker []byte `json:"marker"`
}

func launchHelper(id string, marker []byte) (Helper, error) {
	exe, err := os.Executable()
	if err != nil {
		return Helper{}, err
	}
	b, err := json.Marshal(holdInput{id, marker})
	if err != nil {
		return Helper{}, err
	}
	cmd := exec.Command(exe, "guest-hold")
	cmd.Stdin = bytes.NewReader(b)
	cmd.Stdout = nil
	cmd.Stderr = nil
	cmd.SysProcAttr = &unix.SysProcAttr{Setsid: true}
	if err := cmd.Start(); err != nil {
		return Helper{}, err
	}
	if err := cmd.Process.Release(); err != nil {
		return Helper{}, err
	}
	for range 100 {
		b, err := safefile.ReadRegular("/afterstate", "helper.json", 4096)
		if err == nil {
			var h Helper
			if json.Unmarshal(b, &h) == nil && h.PID > 1 {
				return h, nil
			}
		}
		time.Sleep(20 * time.Millisecond)
	}
	return Helper{}, ErrGuest
}

func Hold(r io.Reader) error {
	var input holdInput
	if err := json.NewDecoder(io.LimitReader(r, 4096)).Decode(&input); err != nil {
		return ErrGuest
	}
	if authorized(input.ID) != nil || len(input.Marker) != 32 {
		return ErrGuest
	}
	f, err := safefile.Open("/afterstate", "unlinked-payload", unix.O_RDWR|unix.O_CREAT|unix.O_EXCL, 0600)
	if err != nil {
		return err
	}
	defer func() { _ = f.Close() }()
	if _, err := f.Write(input.Marker); err != nil {
		return err
	}
	identity, err := fileID(f)
	if err != nil {
		return err
	}
	if err := os.Remove("/afterstate/unlinked-payload"); err != nil {
		return err
	}
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return err
	}
	defer func() { _ = l.Close() }()
	dir, err := os.Open("/proc/self")
	if err != nil {
		return err
	}
	start, _, err := processIdentity(dir)
	_ = dir.Close()
	if err != nil {
		return err
	}
	h := Helper{os.Getpid(), start, int(f.Fd()), identity, l.Addr().(*net.TCPAddr).Port}
	b, err := json.Marshal(h)
	if err != nil {
		return err
	}
	if err := safefile.WritePrivate("/afterstate", "helper.json", b); err != nil {
		return err
	}
	for {
		c, err := l.Accept()
		if err != nil {
			return err
		}
		_ = c.SetDeadline(time.Now().Add(time.Second))
		request := make([]byte, 33)
		_, err = io.ReadFull(c, request)
		if err == nil && string(request) == input.ID+"\n" {
			_, _ = c.Write(input.Marker)
		}
		_ = c.Close()
	}
}

// FixtureReset is deliberately limited to known test files and the owned helper.
// The enclosing disposable environment owns final IPC cleanup.
func FixtureReset(m Manifest, hidden bool, kill bool) error {
	if authorized(m.ID) != nil {
		return ErrGuest
	}
	for _, r := range m.Resources {
		root, ok := roots[r.Probe]
		if !ok || r.Probe == "shm_file" || r.Probe == "persistent_file" || (!hidden && strings.HasSuffix(string(r.Probe), "hidden")) {
			continue
		}
		if inspectFile(m, r) != audit.Matching {
			return ErrGuest
		}
		if err := os.Remove(filepath.Join(root, name(m.ID, r.Probe))); err != nil {
			return err
		}
	}
	if kill {
		fd, dir, err := pinnedHelper(m.Helper)
		if err != nil {
			return err
		}
		defer func() { _ = unix.Close(fd) }()
		defer func() { _ = dir.Close() }()
		if err := unix.PidfdSendSignal(fd, unix.SIGKILL, nil, 0); err != nil {
			return err
		}
		for range 100 {
			_, state, err := processIdentity(dir)
			if err != nil || state == "Z" || state == "X" {
				return nil
			}
			time.Sleep(10 * time.Millisecond)
		}
		return ErrGuest
	}
	return nil
}
