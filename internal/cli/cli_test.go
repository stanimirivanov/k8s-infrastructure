package cli_test

import (
	"bytes"
	"errors"
	"strings"
	"testing"

	"github.com/stanimirivanov/k8s-infrastructure/internal/cli"
	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

func TestDiscoveryAndHistoricalPreview(t *testing.T) {
	for _, c := range []struct {
		args   []string
		code   int
		stdout string
	}{
		{nil, 0, "Disposable"},
		{[]string{"disposable", "--help"}, 0, "disposable preview SELECTION | preflight SELECTION CHECKOUT | stage SELECTION CHECKOUT --execute\n"},
		{[]string{"preview", "--help"}, 0, "preview ACTION [--profile pilot|retained-434] [--plan-sha256 VALUE] [--expected-cluster-uid VALUE]\n"},
		{[]string{"preview", "observe", "--profile"}, 2, ""},
		{[]string{"preview", "observe", "plan-create"}, 2, ""},
		{[]string{"preview", "observe", "--profile=unknown"}, 2, ""},
		{[]string{"unknown"}, 2, ""},
		{[]string{"disposable"}, 2, ""},
		{[]string{"disposable", "up", "/private/selection.toml"}, 2, ""},
		{[]string{"plan", "target", "environment", "--provider"}, 2, ""},
		{[]string{"plan", "target", "environment", "--provider="}, 2, ""},
		{[]string{"preview", "observe"}, 0, "Offline preview observe on perfeng-iac-pilot-74 using the laptop's default Docker daemon.\n"},
		{[]string{"preview", "bootstrap", "--profile", "retained-434", "--expected-cluster-uid", "ignored"}, 0, "Offline preview bootstrap on perfeng-retained-434 using the laptop's default Docker daemon.\n"},
		{[]string{"preview", "apply-destroy", "--profile=retained-434"}, 1, "Retirement of this retained profile requires a separate workflow.\n"},
		{[]string{"preview", "observe", "--profile", "pilot", "--profile=pilot"}, 2, ""},
		{[]string{"preview", "observe", "--execute"}, 2, ""},
		{[]string{"apply", "target", "plan", "digest", "approver", "time", "--provider", "/arbitrary"}, 1, ""},
	} {
		t.Run(strings.Join(c.args, " "), func(t *testing.T) {
			var out, stderr bytes.Buffer
			if code := cli.Run(c.args, &out, &stderr, cli.Operations{}); code != c.code {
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

func TestDisposableDispatch(t *testing.T) {
	previewCalls, preflightCalls := 0, 0
	operations := cli.Operations{
		Preview: func(path string) (map[string]any, error) {
			previewCalls++
			if path != "/private/selection.toml" {
				t.Fatal("unexpected selection")
			}
			return map[string]any{"execution": "not-performed", "localOwner": "absent"}, nil
		},
		Preflight: func(selection, checkout string) (disposable.Report, error) {
			preflightCalls++
			if selection != "/private/selection.toml" || checkout != "/reviewed" {
				t.Fatal("unexpected preflight inputs")
			}
			return disposable.Report{Execution: "not-performed", Blockers: map[string]string{"releaseInputs": "Inspect staging."}}, nil
		},
	}
	var stdout, stderr bytes.Buffer
	if code := cli.Run([]string{"disposable", "preview", "/private/selection.toml"}, &stdout, &stderr, operations); code != 0 || previewCalls != 1 || preflightCalls != 0 || !strings.Contains(stdout.String(), `"localOwner": "absent"`) {
		t.Fatal("preview dispatch failed")
	}
	stdout.Reset()
	if code := cli.Run([]string{"disposable", "preflight", "/private/selection.toml", "/reviewed"}, &stdout, &stderr, operations); code != 1 || previewCalls != 1 || preflightCalls != 1 || !strings.Contains(stdout.String(), `"releaseInputs": "Inspect staging."`) {
		t.Fatal("preflight refusal dispatch failed")
	}
	stdout.Reset()
	operations.Preview = func(string) (map[string]any, error) { return nil, errors.New("private-marker") }
	if code := cli.Run([]string{"disposable", "preview", "/private/selection.toml"}, &stdout, &stderr, operations); code != 1 || stdout.Len() != 0 || strings.Contains(stderr.String(), "private-marker") {
		t.Fatal("private refusal exposed")
	}
}

func TestUnconvertedRouteGrammar(t *testing.T) {
	for _, c := range []struct {
		args []string
		code int
	}{
		{[]string{"disposable", "preview", "/private/selection.toml"}, 1},
		{[]string{"disposable", "preview", "/private/selection.toml", "--execute"}, 2},
		{[]string{"disposable", "preview", "/private/selection.toml", "/provider"}, 2},
		{[]string{"disposable", "preflight", "/private/selection.toml", "/provider"}, 1},
		{[]string{"disposable", "preflight", "/private/selection.toml", "provider"}, 2},
		{[]string{"disposable", "stage", "/private/selection.toml", "/provider"}, 2},
		{[]string{"disposable", "stage", "/private/selection.toml", "/provider", "--execute", "--execute"}, 2},
		{[]string{"disposable", "stage", "--execute", "/private/selection.toml", "/provider"}, 1},
		{[]string{"plan", "target", "environment", "--provider", "/provider"}, 1},
		{[]string{"plan", "target", "environment"}, 2},
		{[]string{"plan", "target", "environment", "--provider", "/provider", "--provider=/provider"}, 2},
	} {
		var stdout, stderr bytes.Buffer
		if code := cli.Run(c.args, &stdout, &stderr, cli.Operations{}); code != c.code || stdout.Len() != 0 {
			t.Errorf("%q: code %d, want %d; %q", c.args, code, c.code, stdout.String())
		}
	}
}
