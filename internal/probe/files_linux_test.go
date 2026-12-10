//go:build linux && (amd64 || arm64)

package probe

import (
	"bytes"
	"github.com/deavgprime/afterstate/audit"
	"github.com/deavgprime/afterstate/internal/safefile"
	"golang.org/x/sys/unix"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestFileObservationCornerCases(t *testing.T) {
	for _, scenario := range []string{"matching", "append", "truncate", "mutate", "replace", "symlink", "absent", "denied", "reused_inode", "unknown_birth", "fifo", "directory"} {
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
			case "reused_inode":
				// Keep device/inode equal while representing an older inode lifetime.
				r.Identity.BirthSeconds--
				want = audit.Replaced
			case "unknown_birth":
				r.Identity.BirthKnown = false
				want = audit.Replaced
			case "fifo", "directory":
				err = os.Remove(path)
				if err == nil && scenario == "fifo" {
					err = unix.Mkfifo(path, 0600)
				} else if err == nil {
					err = os.Mkdir(path, 0700)
				}
				want = audit.Replaced
			}
			if !identity.BirthKnown && (want == audit.Matching || want == audit.Changed) {
				want = audit.Replaced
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
