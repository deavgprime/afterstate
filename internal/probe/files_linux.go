//go:build linux && (amd64 || arm64)

package probe

import (
	"errors"
	"github.com/deavgprime/afterstate/audit"
	"github.com/deavgprime/afterstate/internal/safefile"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"strings"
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
	id := FileIdentity{Device: st.Dev, Inode: st.Ino}
	var extended unix.Statx_t
	if err := unix.Statx(int(f.Fd()), "", unix.AT_EMPTY_PATH, unix.STATX_BTIME, &extended); err != nil {
		return FileIdentity{}, err
	}
	if extended.Mask&unix.STATX_BTIME != 0 {
		id.BirthKnown = true
		id.BirthSeconds = extended.Btime.Sec
		id.BirthNanoseconds = extended.Btime.Nsec
	}
	return id, nil
}

func classifyError(err error) audit.State {
	if errors.Is(err, unix.EACCES) || errors.Is(err, unix.EPERM) {
		return audit.Denied
	}
	if errors.Is(err, unix.ENOSYS) || errors.Is(err, unix.ENOTSUP) {
		return audit.Unavailable
	}
	if errors.Is(err, unix.ELOOP) || errors.Is(err, unix.EXDEV) || errors.Is(err, unix.ESTALE) {
		return audit.Replaced
	}
	return audit.Broken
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
	if errors.Is(err, ErrGuest) {
		return audit.Replaced
	}
	if err != nil {
		return classifyError(err)
	}
	// Device and inode alone can match a new object after inode reuse.
	if !id.BirthKnown || !r.Identity.BirthKnown || id != r.Identity {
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
