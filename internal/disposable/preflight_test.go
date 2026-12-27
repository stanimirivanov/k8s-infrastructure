package disposable_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"testing"

	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

type hostFixture struct {
	replies map[string]string
	calls   []string
}

func (h *hostFixture) Run(_ context.Context, args []string) (string, error) {
	key := strings.Join(args, " ")
	h.calls = append(h.calls, key)
	if reply, ok := h.replies[key]; ok {
		return reply, nil
	}
	return "", errors.New("private-marker")
}
func (h *hostFixture) AvailableMemory() (int64, error)          { return 10 * 1024 * 1024 * 1024, nil }
func (h *hostFixture) Disk(_ string) (int64, bool, error)       { return 100, true, nil }
func (h *hostFixture) StateVacant(disposable.Target) bool       { return true }
func (h *hostFixture) ListenerAvailable(disposable.Target) bool { return true }

func TestPreflightChecksSelectedHostAndKeepsEvidencePrivate(t *testing.T) {
	target, err := disposable.ParseSelection("/private/selection.toml", []byte(selection))
	if err != nil {
		t.Fatal(err)
	}
	host := &hostFixture{replies: map[string]string{
		"kubectl version --client -o json":     `{"clientVersion":{"gitVersion":"v1.35.0"},"kustomizeVersion":"v5.7.1"}`,
		"kind version":                         "kind v0.31.0 go1.27 linux/amd64",
		"helm version --template {{.Version}}": "v4.1.4",
		"docker --version":                     "Docker version 29.0.0, build fixture",
		"docker context inspect default --format {{json .Endpoints.docker.Host}}": `"unix:///private-marker"`,
		"kind get clusters": "different",
		"docker --context default ps --all --format {{.Names}}":                                             "unrelated",
		"docker --context default image inspect --format {{.Os}}/{{.Architecture}} " + disposable.NodeImage: "linux/amd64",
		"docker --context default info --format " + disposable.EngineInfoFormat:                             `{"os":"linux","architecture":"amd64","cpus":8,"memory":12884901888,"root":"/private-marker","version":"29.0.0"}`,
		"docker --context default stats --no-stream --format {{.CPUPerc}} {{.MemUsage}}":                    "20.00% 2GiB / 12GiB",
	}}
	inputs := disposable.InputStatus{Profile: true, Network: true, Values: true, Database: true, ReleaseInputs: "not-staged"}
	result := disposable.AssessCreation(context.Background(), target, inputs, host)
	if len(result.Blockers) != 0 || result.Observed["engineFreeBytes"] != int64(10*1024*1024*1024) || result.Observed["releaseInputs"] != "not-staged" {
		t.Fatalf("unexpected result: %+v", result)
	}
	host.replies["docker --context default stats --no-stream --format {{.CPUPerc}} {{.MemUsage}}"] = "450.00% 5GiB / 12GiB"
	host.replies["docker --context default ps --all --format {{.Names}}"] = "sandbox-local-worker"
	host.replies["docker --context default image inspect --format {{.Os}}/{{.Architecture}} "+disposable.NodeImage] = ""
	inputs.ReleaseInputs = ""
	result = disposable.AssessCreation(context.Background(), target, inputs, host)
	for _, name := range []string{"freeCpu", "freeMemory", "containers", "nodeImage", "releaseInputs"} {
		if _, ok := result.Blockers[name]; !ok {
			t.Errorf("missing blocker %s", name)
		}
	}
	host.replies["docker context inspect default --format {{json .Endpoints.docker.Host}}"] = `"ssh://private-marker"`
	host.calls = nil
	result = disposable.AssessCreation(context.Background(), target, inputs, host)
	if _, ok := result.Blockers["context"]; !ok {
		t.Error("remote context accepted")
	}
	for _, call := range host.calls {
		if strings.HasPrefix(call, "docker --context") || strings.HasPrefix(call, "kind get") {
			t.Errorf("daemon reached: %s", call)
		}
	}
	raw, err := json.Marshal(result)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(raw), "private-marker") {
		t.Fatal("private diagnostics escaped")
	}
	if len(host.calls) != 5 {
		t.Fatal(fmt.Sprintf("expected five prerequisite calls, got %v", host.calls))
	}
}
