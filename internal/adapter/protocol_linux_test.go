//go:build linux

package adapter

import (
	"context"
	"errors"
	"github.com/deavgprime/afterstate/audit"
	"golang.org/x/sys/unix"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const fakeAdapter = `#!/usr/bin/env python3
import json,os,sys,pathlib
q=json.load(sys.stdin)
p=pathlib.Path(__file__).parent/(q['session']+'.state')
op=q['operation'];generation='1'*32
if op=='create':
    p.write_text('allocated')
    if os.environ.get('AFTERSTATE_TEST_DROP_CREATE')=='1': sys.exit(7)
if op=='cleanup' and p.exists():p.unlink()
state='matching' if op=='prepare' else 'absent'
observations=[{'probe':r['probe'],'state':state} for r in q['contract']['rules']] if op in ('prepare','observe') else []
response={'version':'afterstate/adapter/v1','request':q['request'],'session':q['session'],'operation':op,'status':'complete','capabilities':['create','prepare','reset','observe','cleanup','reconcile'],'generation':generation,'allocations':int(p.exists()),'observations':observations}
if os.environ.get('AFTERSTATE_TEST_STALE')=='1':response['request']='0'*32
print(json.dumps(response))
`

func TestExecutableAdapterAndLostResponse(t *testing.T) {
	for _, lost := range []bool{false, true} {
		t.Run(map[bool]string{false: "complete", true: "lost-response"}[lost], func(t *testing.T) {
			root := t.TempDir()
			path := filepath.Join(root, "adapter")
			if err := os.WriteFile(path, []byte(fakeAdapter), 0700); err != nil {
				t.Fatal(err)
			}
			if lost {
				t.Setenv("AFTERSTATE_TEST_DROP_CREATE", "1")
			}
			c := audit.Contract{Version: audit.Version, Operation: audit.Reset, Rules: []audit.Rule{{Probe: "tmp_visible", Expectation: audit.Remove}}}
			r, err := RunExecutable(context.Background(), path, filepath.Join(root, "recovery"), c)
			if !lost && (err != nil || r.ExitCode != 0) {
				t.Fatal("adapter did not produce expected result")
			}
			if lost && err == nil {
				t.Fatal("lost create response accepted")
			}
			remaining, err := filepath.Glob(filepath.Join(root, "*.state"))
			if err != nil || len(remaining) != 0 {
				t.Fatal("owned allocation survived cleanup")
			}
			if err := RecoverExecutable(context.Background(), path, filepath.Join(root, "recovery"), c); err != nil {
				t.Fatal("idempotent recovery failed")
			}
		})
	}
}

func TestProtocolBinding(t *testing.T) {
	root := t.TempDir()
	path := filepath.Join(root, "adapter")
	if err := os.WriteFile(path, []byte(fakeAdapter), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("AFTERSTATE_TEST_STALE", "1")
	c := audit.Contract{Version: audit.Version, Operation: audit.Reset, Rules: []audit.Rule{{Probe: "tmp_visible", Expectation: audit.Remove}}}
	if _, err := RunExecutable(context.Background(), path, filepath.Join(root, "recovery"), c); err == nil {
		t.Fatal("stale response accepted")
	}
}

func TestEvidenceDestinationSymlink(t *testing.T) {
	root := t.TempDir()
	executable := filepath.Join(root, "adapter")
	if err := os.WriteFile(executable, []byte(fakeAdapter), 0700); err != nil {
		t.Fatal(err)
	}
	work := filepath.Join(root, "private")
	if err := os.Mkdir(work, 0700); err != nil {
		t.Fatal(err)
	}
	target := filepath.Join(root, "unrelated.txt")
	if err := os.WriteFile(target, []byte("unrelated user content"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(target, filepath.Join(work, "evidence.json")); err != nil {
		t.Fatal(err)
	}
	c := audit.Contract{Version: audit.Version, Operation: audit.Reset, Rules: []audit.Rule{{Probe: "tmp_visible", Expectation: audit.Remove}}}
	r, err := RunExecutable(context.Background(), executable, work, c)
	b, readErr := os.ReadFile(target)
	if readErr != nil {
		t.Fatal(readErr)
	}
	if string(b) != "unrelated user content" {
		t.Fatalf("unrelated symlink target overwritten; execution error=%v, exit=%d", err, r.ExitCode)
	}
}

func TestCancellationDuringCleanupCannotPass(t *testing.T) {
	root := t.TempDir()
	executable := filepath.Join(root, "adapter")
	script := strings.Replace(fakeAdapter, "import json,os,sys,pathlib", "import json,os,sys,pathlib,time", 1)
	script = strings.Replace(script, "if op=='cleanup' and p.exists():p.unlink()", "if op=='cleanup':\n    (pathlib.Path(__file__).parent/'cancel-now').touch()\n    time.sleep(0.2)\nif op=='cleanup' and p.exists():p.unlink()", 1)
	if err := os.WriteFile(executable, []byte(script), 0700); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan struct{})
	defer close(done)
	go func() {
		for {
			select {
			case <-done:
				return
			default:
			}
			if _, err := os.Stat(filepath.Join(root, "cancel-now")); err == nil {
				cancel()
				return
			}
			time.Sleep(time.Millisecond)
		}
	}()
	c := audit.Contract{Version: audit.Version, Operation: audit.Reset, Rules: []audit.Rule{{Probe: "tmp_visible", Expectation: audit.Remove}}}
	r, err := RunExecutable(ctx, executable, filepath.Join(root, "recovery"), c)
	if ctx.Err() == nil {
		t.Fatal("cancellation was not delivered")
	}
	if err == nil && r.ExitCode == 0 {
		t.Fatal("cancelled session returned a successful execution after cleanup")
	}
}

func TestAdapterFailureMatrixAndRecovery(t *testing.T) {
	for _, stage := range operations {
		if stage == "resume" || stage == "recreate" {
			continue
		}
		t.Run(stage, func(t *testing.T) {
			root := t.TempDir()
			executable := filepath.Join(root, "adapter")
			script := strings.Replace(fakeAdapter, "if op=='create':", "if op==os.environ.get('AFTERSTATE_TEST_FAIL_AT'): sys.exit(7)\nif op=='create':", 1)
			if err := os.WriteFile(executable, []byte(script), 0700); err != nil {
				t.Fatal(err)
			}
			t.Setenv("AFTERSTATE_TEST_FAIL_AT", stage)
			c := audit.Contract{Version: audit.Version, Operation: audit.Reset, Rules: []audit.Rule{{Probe: "tmp_visible", Expectation: audit.Remove}}}
			work := filepath.Join(root, "recovery")
			report, err := RunExecutable(context.Background(), executable, work, c)
			if err == nil && report.ExitCode < 2 {
				t.Fatal("failed adapter phase produced a complete verdict")
			}
			t.Setenv("AFTERSTATE_TEST_FAIL_AT", "")
			if err := RecoverExecutable(context.Background(), executable, work, c); err != nil {
				t.Fatal("phase recovery failed")
			}
			if err := RecoverExecutable(context.Background(), executable, work, c); err != nil {
				t.Fatal("repeated recovery failed")
			}
			remaining, err := filepath.Glob(filepath.Join(root, "*.state"))
			if err != nil || len(remaining) != 0 {
				t.Fatal("allocation survived recovery")
			}
		})
	}
}

func TestRequiredCapabilityRejectedBeforeAllocation(t *testing.T) {
	root := t.TempDir()
	executable := filepath.Join(root, "adapter")
	script := strings.Replace(fakeAdapter, "'reset',", "", 1)
	if err := os.WriteFile(executable, []byte(script), 0700); err != nil {
		t.Fatal(err)
	}
	c := audit.Contract{Version: audit.Version, Operation: audit.Reset, Rules: []audit.Rule{{Probe: "tmp_visible", Expectation: audit.Remove}}}
	_, err := RunExecutable(context.Background(), executable, filepath.Join(root, "recovery"), c)
	if !errors.Is(err, ErrUnsupported) {
		t.Fatal("missing capability accepted")
	}
	remaining, err := filepath.Glob(filepath.Join(root, "*.state"))
	if err != nil || len(remaining) != 0 {
		t.Fatal("allocated before capability negotiation")
	}
}

func TestDurableWriteFailureAfterAllocation(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("DAC write-denial control requires an unprivileged user")
	}
	root := t.TempDir()
	executable := filepath.Join(root, "adapter")
	work := filepath.Join(root, "recovery")
	script := strings.Replace(fakeAdapter, "p.write_text('allocated')", "p.write_text('allocated')\n    (pathlib.Path(__file__).parent/'recovery').chmod(0o500)", 1)
	if err := os.WriteFile(executable, []byte(script), 0700); err != nil {
		t.Fatal(err)
	}
	defer func() { _ = os.Chmod(work, 0700) }()
	c := audit.Contract{Version: audit.Version, Operation: audit.Reset, Rules: []audit.Rule{{Probe: "tmp_visible", Expectation: audit.Remove}}}
	report, err := RunExecutable(context.Background(), executable, work, c)
	if err == nil && report.ExitCode < 2 {
		t.Fatal("durable write failure passed")
	}
	original, err := os.ReadFile(filepath.Join(work, "journal.json"))
	if err != nil || !strings.Contains(string(original), `"phase":"intent"`) {
		t.Fatal("previous durable intent lost")
	}
	if err := os.Chmod(work, 0700); err != nil {
		t.Fatal(err)
	}
	if err := RecoverExecutable(context.Background(), executable, work, c); err != nil {
		t.Fatal("recovery after write failure failed")
	}
	remaining, err := filepath.Glob(filepath.Join(root, "*.state"))
	if err != nil || len(remaining) != 0 {
		t.Fatal("allocation survived durable write failure")
	}
}

func TestExecutableIdentityRejectsSpecialAndOversizedFiles(t *testing.T) {
	root := t.TempDir()
	fifo := filepath.Join(root, "fifo")
	if err := unix.Mkfifo(fifo, 0600); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() { _, err := executableIdentity(fifo); done <- err }()
	select {
	case err := <-done:
		if !errors.Is(err, ErrCommand) {
			t.Fatal("FIFO executable accepted")
		}
	case <-time.After(time.Second):
		t.Fatal("identity read blocked on FIFO")
	}
	large := filepath.Join(root, "large")
	f, err := os.Create(large)
	if err != nil {
		t.Fatal(err)
	}
	err = f.Truncate((64 << 20) + 1)
	_ = f.Close()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := executableIdentity(large); !errors.Is(err, ErrCommand) {
		t.Fatal("oversized executable accepted")
	}
}
