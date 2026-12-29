package disposable_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"strings"
	"testing"

	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

type hostFixture struct {
	available int64
	replies   map[string]string
	calls     []string
}

func (h *hostFixture) Run(_ context.Context, args []string) (string, error) {
	key := strings.Join(args, " ")
	h.calls = append(h.calls, key)
	if reply, ok := h.replies[key]; ok {
		return reply, nil
	}
	return "", errors.New("private-marker")
}
func (h *hostFixture) AvailableMemory() (int64, error)          { return h.available, nil }
func (h *hostFixture) Disk(_ string) (int64, bool, error)       { return 100, true, nil }
func (h *hostFixture) StateVacant(disposable.Target) bool       { return true }
func (h *hostFixture) ListenerAvailable(disposable.Target) bool { return true }

func TestPreflightChecksSelectedHostAndKeepsEvidencePrivate(t *testing.T) {
	target, err := disposable.ParseSelection("/private/selection.toml", []byte(selection))
	if err != nil {
		t.Fatal(err)
	}
	host := &hostFixture{available: 8589934592, replies: map[string]string{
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
	t.Run("incomplete or overflowed engine observations", func(t *testing.T) {
		fixture := &hostFixture{available: host.available, replies: maps.Clone(host.replies)}
		const stats = "docker --context default stats --no-stream --format {{.CPUPerc}} {{.MemUsage}}"
		for _, raw := range []string{"malformed", "0.00% 999999999TiB / 12GiB", ""} {
			fixture.replies[stats] = raw
			report := disposable.AssessCreation(t.Context(), target, inputs, fixture)
			if (report.Blockers["usage"] != "") != (raw != "") {
				t.Fatal(report)
			}
		}
		delete(fixture.replies, "docker --context default info --format "+disposable.EngineInfoFormat)
		if report := disposable.AssessCreation(t.Context(), target, inputs, fixture); report.Blockers["engine"] == "" {
			t.Fatal(report)
		}
	})
	t.Run("reviewed capacity boundaries", func(t *testing.T) {
		const info = "docker --context default info --format " + disposable.EngineInfoFormat
		const engine = `{"os":"linux","architecture":"amd64","cpus":%d,"memory":%d,"root":"/private-marker","version":"29.0.0"}`
		fixture := &hostFixture{available: 8589934592, replies: maps.Clone(host.replies)}
		fixture.replies[info] = fmt.Sprintf(engine, 4, 12884901888)
		fixture.replies["docker --context default stats --no-stream --format {{.CPUPerc}} {{.MemUsage}}"] = "0.00% 4GiB / 12GiB"
		at := disposable.AssessCreation(t.Context(), target, inputs, fixture)
		minimum, err := json.Marshal(at.Observed["minimumEngine"])
		if err != nil || string(minimum) != `{"cpus":4,"memoryBytes":12884901888}` ||
			at.Observed["nodeCpus"] != 4 || at.Observed["nodeBytes"] != 8589934592 || len(at.Blockers) != 0 {
			t.Fatalf("at minimum: %+v", at)
		}
		fixture.available--
		fixture.replies[info] = fmt.Sprintf(engine, 3, 12884901887)
		below := disposable.AssessCreation(t.Context(), target, inputs, fixture)
		for _, key := range []string{"hostMemory", "engineCpu", "engineMemory", "freeCpu", "freeMemory"} {
			if below.Blockers[key] == "" {
				t.Errorf("missing %s below minimum", key)
			}
		}
	})
	host.replies["docker --context default stats --no-stream --format {{.CPUPerc}} {{.MemUsage}}"] = "450.00% 5GiB / 12GiB"
	host.replies["docker --context default ps --all --format {{.Names}}"] = "sandbox-local-worker"
	host.replies["docker --context default image inspect --format {{.Os}}/{{.Architecture}} "+disposable.NodeImage] = ""
	inputs.ReleaseInputs = "digests-verified"
	result = disposable.AssessCreation(context.Background(), target, inputs, host)
	for _, name := range []string{"freeCpu", "freeMemory", "containers", "nodeImage"} {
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

type unavailableCapacity struct{ *hostFixture }

func (unavailableCapacity) AvailableMemory() (int64, error) { return 0, errors.New("unavailable") }
func (unavailableCapacity) Disk(string) (int64, bool, error) {
	return 0, false, errors.New("unavailable")
}

func TestCancelledObservations(t *testing.T) {
	target, err := disposable.ParseSelection("/private/selection.toml", []byte(selection))
	if err != nil {
		t.Fatal(err)
	}
	host := unavailableCapacity{&hostFixture{}}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	report := disposable.AssessCreation(ctx, target, disposable.InputStatus{Profile: true, Network: true, Values: true, Database: true, ReleaseInputs: "not-staged"}, host)
	if len(host.calls) != 0 || report.Blockers["hostMemory"] == "" || report.Blockers["stateDisk"] == "" || report.Blockers["context"] == "" {
		t.Fatal(report)
	}
}
