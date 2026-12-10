//go:build linux

package adapter

import (
	"testing"
)

func TestLocalEndpoint(t *testing.T) {
	for _, endpoint := range []string{"ssh://host", "tcp://127.0.0.1:2375", "unix://host/socket", "unix:///tmp/../socket", "unix:///socket?x=y", "unix:///socket#fragment", "/var/run/docker.sock"} {
		if localEndpoint(endpoint) {
			t.Fatal("nonlocal endpoint accepted")
		}
	}
	if !localEndpoint("unix:///var/run/docker.sock") {
		t.Fatal("local endpoint rejected")
	}
}
