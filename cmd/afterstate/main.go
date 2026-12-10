package main

import (
	"context"
	"github.com/deavgprime/afterstate/internal/cli"
	"os"
	"os/signal"
	"syscall"
)

func main() {
	ctx := context.Background()
	if len(os.Args) > 1 && (os.Args[1] == "docker" || os.Args[1] == "adapter" || os.Args[1] == "recover") {
		// Stateful host commands need one graceful signal for owned cleanup.
		// Offline readers retain normal signal termination while waiting for input.
		var stop context.CancelFunc
		ctx, stop = signal.NotifyContext(ctx, os.Interrupt, syscall.SIGTERM)
		defer stop()
		go func() { <-ctx.Done(); stop() }()
	}
	os.Exit(cli.Run(ctx, os.Args[1:], os.Stdin, os.Stdout, os.Stderr))
}
