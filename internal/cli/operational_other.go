//go:build !linux || (!amd64 && !arm64)

package cli

import (
	"context"
	"fmt"
	"io"
)

func operational(_ context.Context, _ []string, _ io.Reader, _ io.Writer, diagnostics io.Writer) int {
	_, _ = fmt.Fprintln(diagnostics, "stateful operations require Linux amd64 or arm64")
	return 3
}
