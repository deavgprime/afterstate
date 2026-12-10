//go:build linux

// Package adapter runs bounded trusted adapters and owns their recovery state.
package adapter

import (
	"bytes"
	"context"
	"errors"
	"golang.org/x/sys/unix"
	"os/exec"
	"time"
)

var ErrCommand = errors.New("adapter execution failed")

const outputLimit = 1 << 20

type boundedBuffer struct {
	buffer   bytes.Buffer
	exceeded bool
}

func (b *boundedBuffer) Write(p []byte) (int, error) {
	n := len(p)
	remaining := outputLimit - b.buffer.Len()
	if n > remaining {
		b.exceeded = true
		p = p[:remaining]
	}
	_, _ = b.buffer.Write(p)
	return n, nil
}

// Command retains the unreaped process-group leader until descendants are
// terminated. This prevents a reused PID/group ID from receiving cleanup signals.
// Adapters must not daemonize or leave the process group.
func Command(ctx context.Context, executable string, args []string, input []byte) ([]byte, error) {
	if len(input) > outputLimit || ctx.Err() != nil {
		return nil, ErrCommand
	}
	cmd := exec.Command(executable, args...)
	cmd.SysProcAttr = &unix.SysProcAttr{Setpgid: true}
	cmd.WaitDelay = time.Second
	cmd.Stdin = bytes.NewReader(input)
	var stdout, stderr boundedBuffer
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr
	if err := cmd.Start(); err != nil {
		return nil, ErrCommand
	}
	ticker := time.NewTicker(5 * time.Millisecond)
	defer ticker.Stop()
	var executionErr error
	reserved := true
wait:
	for {
		var info unix.Siginfo
		err := unix.Waitid(unix.P_PID, cmd.Process.Pid, &info, unix.WEXITED|unix.WNOWAIT|unix.WNOHANG, nil)
		if errors.Is(err, unix.EINTR) {
			continue
		}
		if err != nil {
			reserved = false
			executionErr = ErrCommand
			break
		}
		if info.Signo != 0 {
			break
		}
		select {
		case <-ctx.Done():
			executionErr = ErrCommand
			break wait
		case <-ticker.C:
		}
	}
	// No Wait call has reaped the leader yet, so this process-group ID is reserved.
	if reserved {
		if err := unix.Kill(-cmd.Process.Pid, unix.SIGKILL); err != nil && !errors.Is(err, unix.ESRCH) {
			executionErr = ErrCommand
		}
	}
	if err := cmd.Wait(); err != nil {
		executionErr = ErrCommand
	}
	if stdout.exceeded || stderr.exceeded {
		executionErr = ErrCommand
	}
	if executionErr != nil {
		return nil, ErrCommand
	}
	return stdout.buffer.Bytes(), nil
}
