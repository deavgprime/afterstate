//go:build linux && (amd64 || arm64)

package probe

import (
	"errors"
	"fmt"
	"github.com/deavgprime/afterstate/audit"
	"golang.org/x/sys/unix"
	"io"
	"net"
	"os"
	"strconv"
	"strings"
	"time"
)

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
		if err != nil {
			return -1, nil, err
		}
		return -1, nil, unix.ESTALE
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
