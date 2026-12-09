//go:build linux && (amd64 || arm64)

package probe

import (
	"bytes"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"
	"unsafe"

	"github.com/deavgprime/afterstate/audit"
	"github.com/deavgprime/afterstate/internal/safefile"
	"golang.org/x/sys/unix"
)

var roots = map[audit.Probe]string{"tmp_visible": "/tmp", "tmp_hidden": "/tmp", "var_tmp_visible": "/var/tmp", "var_tmp_hidden": "/var/tmp", "cache_visible": "/root/.cache", "cache_hidden": "/root/.cache", "shm_file": "/dev/shm", "persistent_file": "/persistent"}

func name(id string, p audit.Probe) string {
	prefix := "afterstate-"
	if strings.HasSuffix(string(p), "hidden") {
		prefix = "." + prefix
	}
	return prefix + id + "-" + string(p)
}
func authorized(id string) error {
	if !validID(id) {
		return ErrGuest
	}
	b, err := safefile.ReadRegular("/afterstate", "owner", 32)
	if err != nil || string(b) != id {
		return ErrGuest
	}
	return nil
}
func fileID(f *os.File) (FileIdentity, error) {
	var st unix.Stat_t
	err := unix.Fstat(int(f.Fd()), &st)
	if err != nil {
		return FileIdentity{}, err
	}
	if st.Mode&unix.S_IFMT != unix.S_IFREG {
		return FileIdentity{}, ErrGuest
	}
	return FileIdentity{st.Dev, st.Ino}, nil
}
func classifyError(err error) audit.State {
	if errors.Is(err, unix.EACCES) || errors.Is(err, unix.EPERM) {
		return audit.Denied
	}
	if errors.Is(err, unix.ENOSYS) || errors.Is(err, unix.ENOTSUP) {
		return audit.Unavailable
	}
	if errors.Is(err, unix.ELOOP) || errors.Is(err, unix.EXDEV) {
		return audit.Replaced
	}
	return audit.Broken
}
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
		r.Identity = FileIdentity{st.Dev, st.Ino}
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
				state = inspectQueue(m, r)
			case "helper_socket":
				state = inspectHelper(m, r.Probe)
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
func inspectFile(m Manifest, r Resource) audit.State {
	root, ok := roots[r.Probe]
	if !ok {
		return audit.Broken
	}
	f, err := safefile.Open(root, name(m.ID, r.Probe), unix.O_RDONLY, 0)
	if errors.Is(err, safefile.ErrRootUnavailable) {
		return classifyError(err)
	}
	if errors.Is(err, unix.ENOENT) {
		return audit.Absent
	}
	if err != nil {
		return classifyError(err)
	}
	defer func() { _ = f.Close() }()
	id, err := fileID(f)
	if err != nil || id != r.Identity {
		return audit.Replaced
	}
	b, err := io.ReadAll(io.LimitReader(f, 33))
	if err != nil {
		return classifyError(err)
	}
	if len(b) == 32 && hash(b) == m.Hash {
		return audit.Matching
	}
	return audit.Changed
}
func inspectShm(m Manifest) audit.State {
	var meta unix.SysvShmDesc
	_, err := unix.SysvShmCtl(m.Shmid, unix.IPC_STAT, &meta)
	// EINVAL also denotes invalid identifiers. It cannot alone prove removal.
	if err != nil {
		if errors.Is(err, unix.EINVAL) || errors.Is(err, unix.EIDRM) {
			return audit.Replaced
		}
		return classifyError(err)
	}
	if int(meta.Ctime) != m.ShmCreated || int(meta.Perm.Seq) != m.ShmSequence || meta.Segsz != 32 {
		return audit.Replaced
	}
	b, err := unix.SysvShmAttach(m.Shmid, 0, unix.SHM_RDONLY)
	if err != nil {
		return classifyError(err)
	}
	state := audit.Changed
	if len(b) == 32 && hash(b) == m.Hash {
		state = audit.Matching
	}
	if unix.SysvShmDetach(b) != nil {
		return audit.Broken
	}
	return state
}

// Linux amd64 and arm64 share this 64-bit mq_attr layout.
type mqAttr struct {
	Flags, Maxmsg, Msgsize, Curmsgs int64
	Reserved                        [4]int64
}

func mqOpen(id string, flags int) (int, error) {
	p, err := unix.BytePtrFromString("afterstate-" + id)
	if err != nil {
		return -1, err
	}
	attr := mqAttr{Maxmsg: 1, Msgsize: 32}
	fd, _, e := unix.Syscall6(unix.SYS_MQ_OPEN, uintptr(unsafe.Pointer(p)), uintptr(flags), 0600, uintptr(unsafe.Pointer(&attr)), 0, 0)
	if e != 0 {
		return -1, e
	}
	return int(fd), nil
}
func mqSend(fd int, b []byte, priority uint32) error {
	if len(b) == 0 {
		return ErrGuest
	}
	_, _, e := unix.Syscall6(unix.SYS_MQ_TIMEDSEND, uintptr(fd), uintptr(unsafe.Pointer(&b[0])), uintptr(len(b)), uintptr(priority), 0, 0)
	if e != 0 {
		return e
	}
	return nil
}
func inspectQueue(m Manifest, r Resource) audit.State {
	fd, err := mqOpen(m.ID, unix.O_RDWR|unix.O_NONBLOCK)
	if errors.Is(err, unix.ENOENT) {
		return audit.Absent
	}
	if err != nil {
		return classifyError(err)
	}
	defer func() { _ = unix.Close(fd) }()
	var st unix.Stat_t
	if unix.Fstat(fd, &st) != nil {
		return audit.Broken
	}
	if (FileIdentity{st.Dev, st.Ino}) != r.Identity {
		return audit.Replaced
	}
	return inspectQueuePayload(fd, m, mqReceive, mqSend)
}

func mqReceive(fd int, b []byte) (int, uint32, error) {
	if len(b) == 0 {
		return 0, 0, ErrGuest
	}
	var priority uint32
	n, _, e := unix.Syscall6(unix.SYS_MQ_TIMEDRECEIVE, uintptr(fd), uintptr(unsafe.Pointer(&b[0])), uintptr(len(b)), uintptr(unsafe.Pointer(&priority)), 0, 0)
	if e != 0 {
		return 0, 0, e
	}
	return int(n), priority, nil
}

func inspectQueuePayload(fd int, m Manifest, receive func(int, []byte) (int, uint32, error), send func(int, []byte, uint32) error) audit.State {
	b := make([]byte, 32)
	n, priority, err := receive(fd, b)
	if err != nil {
		if errors.Is(err, unix.EAGAIN) {
			return audit.Changed
		}
		return classifyError(err)
	}
	if n < 0 || n > len(b) || send(fd, b[:n], priority) != nil {
		return audit.Broken
	}
	if n == 32 && hash(b[:n]) == m.Hash {
		return audit.Matching
	}
	return audit.Changed
}

func processIdentity(dir *os.File) (string, string, error) {
	f, err := unix.Openat(int(dir.Fd()), "stat", unix.O_RDONLY|unix.O_CLOEXEC|unix.O_NOFOLLOW, 0)
	if err != nil {
		return "", "", err
	}
	file := os.NewFile(uintptr(f), "stat")
	defer func() { _ = file.Close() }()
	b, err := io.ReadAll(io.LimitReader(file, 4096))
	if err != nil {
		return "", "", err
	}
	i := strings.LastIndex(string(b), ")")
	if i < 0 {
		return "", "", ErrGuest
	}
	fields := strings.Fields(string(b[i+1:]))
	if len(fields) < 20 {
		return "", "", ErrGuest
	}
	return fields[19], fields[0], nil
}
func pinnedHelper(h Helper) (int, *os.File, error) {
	if h.PID <= 1 {
		return -1, nil, ErrGuest
	}
	fd, err := unix.PidfdOpen(h.PID, 0)
	if err != nil {
		return -1, nil, err
	}
	dir, err := os.Open(fmt.Sprintf("/proc/%d", h.PID))
	if err != nil {
		_ = unix.Close(fd)
		return -1, nil, err
	}
	start, _, err := processIdentity(dir)
	if err != nil || start != h.Start {
		_ = dir.Close()
		_ = unix.Close(fd)
		return -1, nil, ErrGuest
	}
	return fd, dir, nil
}
func inspectHelper(m Manifest, p audit.Probe) audit.State {
	if p == "helper_socket" {
		c, err := net.DialTimeout("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(m.Helper.Port)), time.Second)
		if errors.Is(err, unix.ECONNREFUSED) {
			return audit.Absent
		}
		if err != nil {
			return audit.Denied
		}
		defer func() { _ = c.Close() }()
		if c.SetDeadline(time.Now().Add(time.Second)) != nil {
			return audit.Broken
		}
		if _, err := io.WriteString(c, m.ID+"\n"); err != nil {
			return audit.Broken
		}
		b, err := io.ReadAll(io.LimitReader(c, 33))
		if err != nil {
			return audit.Broken
		}
		if len(b) == 32 && hash(b) == m.Hash {
			return audit.Matching
		}
		return audit.Replaced
	}
	fd, dir, err := pinnedHelper(m.Helper)
	if errors.Is(err, unix.ESRCH) || errors.Is(err, os.ErrNotExist) {
		return audit.Absent
	}
	if err != nil {
		return classifyError(err)
	}
	defer func() { _ = unix.Close(fd) }()
	defer func() { _ = dir.Close() }()
	_, state, err := processIdentity(dir)
	if err != nil {
		return audit.Broken
	}
	if state == "Z" || state == "X" {
		return audit.Absent
	}

	n, err := unix.Openat(int(dir.Fd()), fmt.Sprintf("fd/%d", m.Helper.FD), unix.O_RDONLY|unix.O_NONBLOCK|unix.O_CLOEXEC, 0)
	if errors.Is(err, unix.ENOENT) {
		return audit.Absent
	}
	if err != nil {
		return classifyError(err)
	}
	f := os.NewFile(uintptr(n), "owned-fd")
	defer func() { _ = f.Close() }()
	identity, err := fileID(f)
	if err != nil || identity != m.Helper.Identity {
		return audit.Replaced
	}
	b, err := io.ReadAll(io.LimitReader(f, 33))
	if err != nil {
		return audit.Broken
	}
	if len(b) == 32 && hash(b) == m.Hash {
		return audit.Matching
	}
	return audit.Changed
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
		b, err := os.ReadFile("/afterstate/helper.json")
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
