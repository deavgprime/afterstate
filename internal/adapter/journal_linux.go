//go:build linux

package adapter

import (
	"bytes"
	"encoding/json"
	"errors"
	"github.com/deavgprime/afterstate/audit"
	"github.com/deavgprime/afterstate/internal/safefile"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"path/filepath"
)

var ErrJournal = errors.New("private recovery journal unavailable")

type Journal struct {
	Contract   string   `json:"contract"`
	Version    string   `json:"version"`
	Token      string   `json:"token"`
	Endpoint   string   `json:"endpoint"`
	Engine     string   `json:"engine"`
	Phase      string   `json:"phase"`
	Containers []string `json:"containers"`
	Volumes    []string `json:"volumes"`
}
type Store struct {
	root string
	lock *os.File
}

func OpenStore(root string) (*Store, error) {
	if !filepath.IsAbs(root) {
		return nil, ErrJournal
	}
	if err := os.Mkdir(root, 0700); err != nil && !os.IsExist(err) {
		return nil, ErrJournal
	}
	st, err := os.Lstat(root)
	if err != nil || !st.IsDir() || st.Mode().Perm() != 0700 {
		return nil, ErrJournal
	}
	lock, err := safefile.Open(root, "session.lock", unix.O_RDWR|unix.O_CREAT, 0600)
	if err != nil {
		return nil, ErrJournal
	}
	var stat unix.Stat_t
	if unix.Fstat(int(lock.Fd()), &stat) != nil || stat.Uid != uint32(os.Getuid()) || stat.Mode&0777 != 0600 || stat.Mode&unix.S_IFMT != unix.S_IFREG {
		_ = lock.Close()
		return nil, ErrJournal
	}
	if err := unix.Flock(int(lock.Fd()), unix.LOCK_EX|unix.LOCK_NB); err != nil {
		_ = lock.Close()
		return nil, ErrJournal
	}
	return &Store{root, lock}, nil
}
func (s *Store) Close() error { return s.lock.Close() }
func (s *Store) Write(j Journal) error {
	b, err := json.Marshal(j)
	if err != nil {
		return ErrJournal
	}
	if safefile.WritePrivate(s.root, "journal.json", b) != nil {
		return ErrJournal
	}
	return nil
}
func (s *Store) Read() (Journal, error) {
	var j Journal
	f, err := safefile.Open(s.root, "journal.json", unix.O_RDONLY, 0)
	if err != nil {
		return j, err
	}
	defer func() { _ = f.Close() }()
	b, err := io.ReadAll(io.LimitReader(f, 65537))
	if err != nil || len(b) > 65536 || audit.DecodeStrict(bytes.NewReader(b), &j) != nil {
		return j, ErrJournal
	}
	if len(j.Token) != 32 || j.Version != "afterstate/journal/v1" || len(j.Engine) == 0 || len(j.Containers) > 16 || len(j.Volumes) > 4 {
		return j, ErrJournal
	}
	return j, nil
}
