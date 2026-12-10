//go:build linux || darwin

package main

import (
	"os"
	"os/exec"
	"syscall"
	"testing"
	"time"
)

func TestOfflineInputTerminatesOnSignal(t *testing.T) {
	if os.Getenv("AFTERSTATE_TEST_OFFLINE_SIGNAL") == "1" {
		os.Args = []string{"afterstate", os.Getenv("AFTERSTATE_TEST_OFFLINE_COMMAND")}
		main()
		return
	}
	executable, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	for _, command := range []string{"evaluate", "evaluate-clone"} {
		t.Run(command, func(t *testing.T) {
			cmd := exec.Command(executable, "-test.run=^TestOfflineInputTerminatesOnSignal$")
			cmd.Env = append(os.Environ(), "AFTERSTATE_TEST_OFFLINE_SIGNAL=1", "AFTERSTATE_TEST_OFFLINE_COMMAND="+command)
			stdin, err := cmd.StdinPipe()
			if err != nil {
				t.Fatal(err)
			}
			defer func() { _ = stdin.Close() }()
			if err := cmd.Start(); err != nil {
				t.Fatal(err)
			}
			defer func() { _ = cmd.Process.Kill() }()
			time.Sleep(100 * time.Millisecond)
			if err := cmd.Process.Signal(syscall.SIGTERM); err != nil {
				t.Fatal(err)
			}
			done := make(chan error, 1)
			go func() { done <- cmd.Wait() }()
			select {
			case err := <-done:
				if err == nil {
					t.Fatal("interrupted evaluation passed")
				}
			case <-time.After(3 * time.Second):
				t.Fatal("first signal did not terminate blocked input")
			}
		})
	}
}
