package cli_test

import (
	"bytes"
	"strings"
	"testing"

	"github.com/stanimirivanov/k8s-infrastructure/internal/cli"
)

func TestDiscoveryAndHistoricalPreview(t *testing.T) {
	for _, c := range []struct {
		args   []string
		code   int
		stdout string
	}{
		{nil, 0, "Disposable"},
		{[]string{"preview", "observe"}, 0, "Offline preview observe on perfeng-iac-pilot-74 using the laptop's default Docker daemon.\n"},
		{[]string{"preview", "bootstrap", "--profile", "retained-434", "--expected-cluster-uid", "ignored"}, 0, "Offline preview bootstrap on perfeng-retained-434 using the laptop's default Docker daemon.\n"},
		{[]string{"preview", "apply-destroy", "--profile=retained-434"}, 1, "Retirement of this retained profile requires a separate workflow.\n"},
		{[]string{"preview", "observe", "--profile", "pilot", "--profile=pilot"}, 2, ""},
		{[]string{"preview", "observe", "--execute"}, 2, ""},
		{[]string{"apply", "target", "plan", "digest", "approver", "time", "--provider", "/arbitrary"}, 1, ""},
	} {
		t.Run(strings.Join(c.args, " "), func(t *testing.T) {
			var out, stderr bytes.Buffer
			if code := cli.Run(c.args, &out, &stderr); code != c.code {
				t.Fatalf("code %d, want %d; %s", code, c.code, stderr.String())
			}
			if c.stdout == "Disposable" {
				if !strings.Contains(out.String(), c.stdout) {
					t.Fatalf("discovery: %s", out.String())
				}
			} else if out.String() != c.stdout {
				t.Fatalf("stdout %q, want %q", out.String(), c.stdout)
			}
		})
	}
}
