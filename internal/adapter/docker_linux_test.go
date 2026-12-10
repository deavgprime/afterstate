//go:build linux

package adapter

import (
	"context"
	"encoding/json"
	"github.com/deavgprime/afterstate/audit"
	"os"
	"path/filepath"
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

func TestGuestObservationsRejectAmbiguousJSON(t *testing.T) {
	for _, input := range []string{
		`[{"probe":"tmp_visible","state":"matching","state":"absent"}]`,
		`[{"probe":"tmp_visible","state":"absent","extra":true}]`,
		`[{"probe":"tmp_visible"}]`,
		`[{"probe":"tmp_visible","state":null}]`,
		`null`,
		`[] []`,
	} {
		if _, err := decodeGuestObservations([]byte(input)); err == nil {
			t.Fatal("ambiguous observation accepted")
		}
	}
	got, err := decodeGuestObservations([]byte(`[{"probe":"tmp_visible","state":"absent"}]`))
	if err != nil || len(got) != 1 || got[0].State != "absent" {
		t.Fatal("valid observation rejected")
	}
}

const syntheticDockerCLI = `#!/usr/bin/env python3
import json,pathlib,sys
p=pathlib.Path(__file__).parent/'state.json'
s=json.loads(p.read_text()) if p.exists() else {'owner':'','alive':False,'observations':0}
a=sys.argv[1:]
assert a[0]=='--host' and a[1]=='unix:///synthetic.sock'
a=a[2:]
output=''
if a[0]=='info': output='synthetic-engine'
elif a[0]=='create':
 s['owner']=a[a.index('--label')+1].split('=',1)[1];s['alive']=True;output='1'*64
elif a[:2]==['container','inspect']: output=s['owner']
elif a[:2]==['container','ls']: output='1'*64 if s['alive'] else ''
elif a[:2]==['container','rm']: s['alive']=False
elif a[:2]==['volume','ls']: pass
elif a[0] in ('start','cp'): pass
elif a[0]=='exec':
 if a[-1]=='guest-prepare': output='{}'
 elif a[-1]=='guest-observe':
  s['observations']+=1
  output='[{"probe":"tmp_visible","state":"matching"}]' if s['observations']==1 else '[{"probe":"tmp_visible","state":"matching","state":"absent"}]'
 elif 'mkdir' not in a: raise SystemExit(9)
else: raise SystemExit(9)
p.write_text(json.dumps(s))
print(output)
`

func TestDockerRejectsAmbiguousObservationAndCleansUp(t *testing.T) {
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, "docker"), []byte(syntheticDockerCLI), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", root+":"+os.Getenv("PATH"))
	c := RunConfig{Endpoint: "unix:///synthetic.sock", Workdir: filepath.Join(root, "private"), Binary: "/synthetic-binary", Mode: "noop", Contract: audit.Contract{Version: audit.Version, Operation: audit.Reset, Rules: []audit.Rule{{Probe: "tmp_visible", Expectation: audit.Remove}}}}
	r, err := RunDocker(context.Background(), c)
	if err == nil || r.Counts.Pass != 0 {
		t.Fatal("ambiguous state produced a successful result")
	}
	raw, readErr := os.ReadFile(filepath.Join(root, "state.json"))
	var state struct {
		Alive bool `json:"alive"`
	}
	if readErr != nil || json.Unmarshal(raw, &state) != nil || state.Alive {
		t.Fatal("owned allocation survived rejected observation")
	}
}
