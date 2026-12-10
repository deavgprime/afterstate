//go:build linux && (amd64 || arm64)

package probe

import (
	"errors"
	"github.com/deavgprime/afterstate/audit"
	"golang.org/x/sys/unix"
	"unsafe"
)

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
	var data *byte
	if len(b) != 0 {
		data = &b[0]
	}
	_, _, e := unix.Syscall6(unix.SYS_MQ_TIMEDSEND, uintptr(fd), uintptr(unsafe.Pointer(data)), uintptr(len(b)), uintptr(priority), 0, 0)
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
	if (FileIdentity{Device: st.Dev, Inode: st.Ino}) != r.Identity {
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
