package verify

import (
	"bytes"
	"crypto/sha256"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestCandidateScope(t *testing.T) {
	for _, path := range []string{"clusters/runner.sh", "scripts/runner.py", "internal/cli/run.sh", "cmd/new/main.go", ".github/workflows/extra.yml", "Makefile", "uv.lock", "src/provider.py", "internal/cli/main.go"} {
		if allowed(path, "100644") {
			t.Errorf("accepted %s", path)
		}
	}
	for _, mode := range []string{"100755", "120000", "000000"} {
		if allowed("internal/cli/cli.go", mode) {
			t.Errorf("accepted mode %s", mode)
		}
	}
	if !allowed("internal/cli/cli.go", "100644") {
		t.Fatal("refused restored source")
	}
}

func TestGoLocks(t *testing.T) {
	for name, want := range locks {
		raw, err := os.ReadFile(root + name)
		if err != nil {
			t.Fatal(err)
		}
		if matches(append(raw, ' '), want) || !matches(raw, want) {
			t.Fatalf("invalid or substituted %s", name)
		}
	}
}

const root = "../../../../"
const base = "2968633115e6c3f3a1005be8c7ba7a757f9a9064"

var locks = map[string]string{
	"go.mod": "ee6913a5a11e364c382cf849d8b24f8b454905312557eb309b9d2ec448430454",
	"go.sum": "9408246200fd940c8284ac003d17c04fd96795fdc875df837fd159c34fae98b9",
}

func matches(raw []byte, want string) bool { return fmt.Sprintf("%x", sha256.Sum256(raw)) == want }

// Freeze the legacy surfaces against the reviewed main tree for K1. A new
// command, launcher, cluster file or workflow needs a separate review.
func allowed(path, mode string) bool {
	if mode != "100644" {
		return false
	}
	switch path {
	case "AGENTS.md", "docs/decisions/0018-go-provider-cli.md", "docs/decisions/README.md", "docs/development/go-provider-candidate.md",
		"go.mod", "go.sum", "harness/manifest.toml", ".github/workflows/validate.yml", ".github/workflows/provider-go.yml", ".github/workflows/pr-metadata.yml",
		"cmd/k8s-infrastructure/main.go", "cmd/k8s-infrastructure/testdata/probe.go", "cmd/k8s-infrastructure/testdata/stage/main.go", "internal/prmetadata/main.go":
		return true
	}
	switch path {
	case "internal/cli/cli.go", "internal/disposable/host_linux.go", "internal/disposable/inputs_linux.go", "internal/disposable/owner.go", "internal/disposable/preflight.go", "internal/disposable/preview.go", "internal/disposable/private_linux.go", "internal/disposable/releases.go":
		return true
	}
	dir, file := filepath.Split(path)
	switch dir {
	case "internal/cli/", "internal/disposable/", "cmd/k8s-infrastructure/", "cmd/k8s-infrastructure/testdata/verify/", "internal/prmetadata/":
		return strings.HasSuffix(file, "_test.go")
	}
	return false
}

func TestBranchDelta(t *testing.T) {
	// Bind job-level settings and the complete registration, including the
	// untouched legacy entries. Step fingerprints alone omit job conditions.
	verified(t, root+"harness/manifest.toml", "93615f93253344dfa5891c91b99f616c9f892961808ea58bc711a5fe4a42d8fe")
	verified(t, root+".github/workflows/validate.yml", "96f2e4e7b0535e28139b5f2eab02be40095c48bce5b3887cd55aabe122b25ed6")
	verified(t, root+".github/workflows/provider-go.yml", "2fbbb340ff966abdc261ce4ba7b3860acfa4f7122a6ace8bc4c91f8034a124a7")
	verified(t, root+".github/workflows/pr-metadata.yml", "a9948008ed5e0dac27a6813e658faccb52f6f920c7bfdd2d59620753ae435496")
	cmd := exec.Command("git", "diff", "--raw", "--no-renames", "-z", base, "HEAD", "--")
	cmd.Dir = root
	data, err := cmd.Output()
	if err != nil {
		t.Fatal("need full checkout with reviewed base", err)
	}
	for len(data) > 0 {
		header, rest, ok := bytes.Cut(data, []byte{0})
		path, tail, terminated := bytes.Cut(rest, []byte{0})
		fields := strings.Fields(string(header))
		if !ok || !terminated || len(fields) != 5 {
			t.Fatal("invalid git delta")
		}
		if !allowed(string(path), fields[1]) {
			t.Errorf("unreviewed K1 change %q", path)
		}
		data = tail
	}
}

// Compare the modules actually selected by Go for provider, tests, staging
// and metadata with the frozen checksums. No downloads or replacements.
func TestSelectedModules(t *testing.T) {
	t.Setenv("GOPROXY", "off")
	t.Setenv("GONOPROXY", "none")
	t.Setenv("GOWORK", "off")
	cmd := exec.Command("go", "list", "-mod=readonly", "-deps", "-test", "-f", `{{with .Module}}{{if not .Main}}{{.Path}} {{.Version}} {{.Sum}} {{if .Replace}}replacement{{end}}{{end}}{{end}}`, "./...", "./cmd/k8s-infrastructure/testdata/stage", "./cmd/k8s-infrastructure/testdata/verify")
	cmd.Dir = root
	data, err := cmd.Output()
	if err != nil {
		t.Fatal(err)
	}
	sums := verified(t, root+"go.sum", locks["go.sum"])
	selected := map[string]bool{}
	for line := range strings.Lines(string(data)) {
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		fields := strings.Fields(line)
		if len(fields) != 3 || !strings.HasPrefix(fields[2], "h1:") || !bytes.Contains(sums, []byte(line+"\n")) {
			t.Fatal("unlocked dependency", line)
		}
		selected[fields[0]] = true
	}
	for _, name := range []string{"github.com/pelletier/go-toml/v2", "github.com/stanimirivanov/deployment-primitives", "github.com/yuin/goldmark", "gopkg.in/yaml.v3"} {
		if !selected[name] {
			t.Fatal("missing selected dependency", name)
		}
	}
}

func verified(t *testing.T, path, digest string) []byte {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil || !matches(raw, digest) {
		t.Fatalf("missing or changed %s", filepath.Base(path))
	}
	return raw
}

func writeFixture(t *testing.T, path string, data []byte) {
	t.Helper()
	if err := os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
}
