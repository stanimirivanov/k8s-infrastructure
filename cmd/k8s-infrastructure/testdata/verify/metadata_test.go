package verify

import (
	"bytes"
	"encoding/json"
	"os"
	"os/exec"
	"strings"
	"testing"
)

// Rehearse the proposed trusted bundle alone. Never execute a caller-supplied
// revision. Base qualification compares Git objects separately.
func TestMetadataBundle(t *testing.T) {
	dir := t.TempDir()
	if err := os.MkdirAll(dir+"/internal/prmetadata", 0700); err != nil {
		t.Fatal(err)
	}
	for name, digest := range locks {
		writeFixture(t, dir+"/"+name, verified(t, root+name, digest))
	}
	const source = "internal/prmetadata/main.go"
	writeFixture(t, dir+"/"+source, verified(t, root+source, "1e840f9e09cf9da42fdbf395675b7095812784150fa7daacd266f315224bc152"))
	template, err := os.ReadFile(root + ".github/PULL_REQUEST_TEMPLATE.md")
	if err != nil {
		t.Fatal(err)
	}
	completed := string(bytes.Replace(template, []byte("Closes #"), []byte("Closes #484"), 1))
	t.Setenv("GOWORK", "off")
	t.Setenv("GOTOOLCHAIN", "local")
	t.Setenv("GOPROXY", "off")
	t.Setenv("GONOPROXY", "none")
	t.Setenv("GITHUB_EVENT_PATH", dir+"/event.json")
	binary := dir + "/prmetadata"
	build := exec.CommandContext(t.Context(), "go", "build", "-buildvcs=false", "-mod=readonly", "-trimpath", "-o", binary, "./internal/prmetadata")
	build.Dir = dir
	if out, err := build.CombinedOutput(); err != nil {
		t.Fatalf("building metadata command: %v %s", err, out)
	}
	for _, sample := range []struct {
		body   string
		accept bool
	}{
		{completed, true}, {"Closes\n\n#484", false}, {"<!-- Closes #484 -->", false}, {"`Closes #484`", false}, {completed, true},
	} {
		event, err := json.Marshal(map[string]any{"pull_request": map[string]string{"body": sample.body}})
		if err != nil {
			t.Fatal(err)
		}
		writeFixture(t, dir+"/event.json", event)
		cmd := exec.CommandContext(t.Context(), binary)
		cmd.Dir = t.TempDir()
		out, err := cmd.CombinedOutput()
		if sample.accept {
			if err != nil || len(out) != 0 {
				t.Fatalf("expected acceptance: %v %s", err, out)
			}
		} else if cmd.ProcessState == nil || cmd.ProcessState.ExitCode() != 1 || string(out) != "Expected a pull request event with a visible closing issue reference.\n" {
			t.Fatalf("expected metadata refusal: %v %s", err, out)
		}
		t.Logf("accepted=%t exit=%d", sample.accept, cmd.ProcessState.ExitCode())
	}
}

// Compare an explicitly selected immutable base without checking it out.
// A match is necessary but does not authorize a PR or prove hosted execution.
func TestSelectedMetadataBase(t *testing.T) {
	rev, supplied := os.LookupEnv("K484_METADATA_BASE")
	if !supplied {
		t.Skip("candidate only, trusted base not supplied")
	}
	if len(rev) != 40 || strings.Trim(rev, "0123456789abcdef") != "" {
		t.Fatal("need full base commit")
	}
	cmd := exec.Command("git", "diff", "--no-ext-diff", "--no-textconv", "--exit-code", "--quiet", rev+"^{commit}", "HEAD", "--",
		".github/workflows/pr-metadata.yml", "internal/prmetadata", "go.mod", "go.sum", "vendor", "go.work", "go.work.sum")
	cmd.Dir = root
	if err := cmd.Run(); err != nil {
		t.Fatal("unverified or different trusted metadata bundle", err)
	}
}
