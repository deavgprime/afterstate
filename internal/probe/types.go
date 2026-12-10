// Package probe implements fixtures inside explicitly owned disposable guests.
package probe

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"github.com/deavgprime/afterstate/audit"
)

var ErrGuest = errors.New("guest probe failed")

type FileIdentity struct {
	Device           uint64 `json:"device"`
	Inode            uint64 `json:"inode"`
	BirthKnown       bool   `json:"birth_known"`
	BirthSeconds     int64  `json:"birth_seconds"`
	BirthNanoseconds uint32 `json:"birth_nanoseconds"`
}
type Resource struct {
	Probe    audit.Probe  `json:"probe"`
	Identity FileIdentity `json:"identity"`
	State    audit.State  `json:"state"`
}
type Helper struct {
	PID      int          `json:"pid"`
	Start    string       `json:"start"`
	FD       int          `json:"fd"`
	Identity FileIdentity `json:"identity"`
	Port     int          `json:"port"`
}
type Manifest struct {
	Version     string     `json:"version"`
	ID          string     `json:"id"`
	Hash        string     `json:"hash"`
	Resources   []Resource `json:"resources"`
	IPC         string     `json:"ipc"`
	PIDNS       string     `json:"pidns"`
	NetNS       string     `json:"netns"`
	Shmid       int        `json:"shmid"`
	ShmCreated  int        `json:"shm_created"`
	ShmSequence int        `json:"shm_sequence"`
	Helper      Helper     `json:"helper"`
}

func ID() (string, error) {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	return hex.EncodeToString(b[:]), nil
}
func validID(s string) bool {
	if len(s) != 32 {
		return false
	}
	_, err := hex.DecodeString(s)
	return err == nil
}
func hash(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }
