package main

import (
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
)

func TestInstalled(t *testing.T) {
	must := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	temp := t.TempDir()
	must(os.Chmod(temp, 0700))
	state := temp + "/state"
	bin := temp + "/bin"
	must(os.Mkdir(state, 0700))
	must(os.Mkdir(bin, 0700))
	build := func(name, src string) {
		c := exec.Command("go", "build", "-trimpath", "-o", name, src)
		if out, err := c.CombinedOutput(); err != nil {
			t.Fatal(err, string(out))
		}
	}
	exe := os.Getenv("K484_BINARY")
	if exe == "" {
		exe = temp + "/provider"
		build(exe, ".")
	}
	build(bin+"/probe", "./testdata/probe.go")
	for _, name := range []string{"docker", "kind", "kubectl", "helm", "curl", "wget"} {
		must(os.Symlink("probe", bin+"/"+name))
	}
	absent := func(path string) {
		t.Helper()
		if _, err := os.Lstat(path); !os.IsNotExist(err) {
			t.Fatal("unexpected file", path, err)
		}
	}
	invoke := func(code int, args ...string) string {
		t.Helper()
		cmd := exec.Command(exe, args...)
		cmd.Dir = temp
		cmd.Env = []string{"HOME=" + temp, "PATH=" + bin, "DOCKER_HOST=tcp://invalid"}
		if dir := os.Getenv("K484_COVERDIR"); dir != "" {
			cmd.Env = append(cmd.Env, "GOCOVERDIR="+dir)
		}
		out, err := cmd.CombinedOutput()
		if cmd.ProcessState == nil || cmd.ProcessState.ExitCode() != code || strings.Contains(string(out), "private-marker") {
			t.Fatalf("%v: %v %s", args, err, out)
		}
		absent(temp + "/unexpected")
		return string(out)
	}
	if !strings.Contains(invoke(0), "Disposable") {
		t.Fatal("missing discovery")
	}
	sel := state + "/selection.toml"
	const valid = `version=1
profile="isolated-network-local"
consumer="sandbox"
docker_context="default"
https_port=18443
`
	write := func(path, body string) { must(os.WriteFile(path, []byte(body), 0600)) }
	for _, bad := range []string{valid + "version=1", valid + strings.Repeat(" ", 4096), strings.Replace(valid, "isolated-network-local", "other", 1)} {
		write(sel, bad)
		invoke(1, "disposable", "preview", sel)
	}
	write(sel, valid)
	must(os.Rename(sel, sel+".real"))
	must(os.Symlink(sel+".real", sel))
	invoke(1, "disposable", "preview", sel)
	invoke(1, "disposable", "preflight", sel, temp)
	absent(temp + "/probe")
	absent(state + "/.local")
	must(os.Rename(sel+".real", sel))
	must(os.Chmod(sel, 0644))
	invoke(1, "disposable", "preflight", sel, temp)
	must(os.Chmod(sel, 0600))
	invoke(1, "disposable", "preflight", sel, temp+"/missing")
	absent(temp + "/probe")
	var preview struct {
		Action, LocalOwner, Execution string
		KindConfiguration             json.RawMessage
	}
	view := func(action, owner string) {
		must(json.Unmarshal([]byte(invoke(0, "disposable", "preview", sel)), &preview))
		if preview.Action != action || preview.LocalOwner != owner || preview.Execution != "not-performed" {
			t.Fatal(preview)
		}
	}
	view("up", "absent")
	base := temp + "/clusters/local-kind/isolated-network-local/"
	must(os.MkdirAll(base+"database", 0700))
	for _, name := range []string{"profile.yaml", "releases.json", "database/releases.json", "cilium-values.yaml"} {
		data, err := os.ReadFile("../../clusters/local-kind/isolated-network-local/" + name)
		must(err)
		write(base+name, string(data))
	}
	preflight := func(code int, expected string) {
		t.Helper()
		raw := invoke(code, "disposable", "preflight", sel, temp)
		var report struct {
			Cluster, Execution, DockerContext, NodeImage string
			HTTPSPort                                    int
			Blockers                                     map[string]string
			Unknowns                                     map[string]string
			Observed                                     map[string]any
		}
		must(json.Unmarshal([]byte(raw), &report))
		if report.Cluster != "sandbox-local" || report.DockerContext != "default" || report.HTTPSPort != 18443 || report.NodeImage != "kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f" || report.Execution != "not-performed" {
			t.Fatal(raw)
		}
		if len(report.Unknowns) != 3 || strings.TrimSpace(report.Unknowns["upstream"]) == "" ||
			strings.TrimSpace(report.Unknowns["disk"]) == "" || strings.TrimSpace(report.Unknowns["peak"]) == "" {
			t.Fatalf("unaccounted preflight unknowns: %s", raw)
		}
		if code == 0 {
			if report.Observed["releaseInputs"] != expected || report.Blockers == nil || len(report.Blockers) != 0 {
				t.Fatal(raw)
			}
			must(os.Remove(temp + "/probe"))
		} else if report.Blockers[expected] == "" || len(report.Blockers) != 1 {
			t.Fatal(raw)
		} else if expected == "state" || expected == "listener" {
			must(os.Remove(temp + "/probe"))
		}
		absent(temp + "/probe")
		absent(state + "/.local")
	}
	profile, err := os.ReadFile(base + "profile.yaml")
	must(err)
	write(base+"profile.yaml", "version: 2")
	preflight(1, "profile")
	write(base+"profile.yaml", string(profile))
	invoke(1, "disposable", "stage", sel, temp, "--execute")
	absent(temp + "/probe")
	preflight(0, "not-staged")
	lock, err := os.Open(state)
	must(err)
	must(syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB))
	preflight(1, "state")
	must(lock.Close())
	socket, err := syscall.Socket(syscall.AF_INET, syscall.SOCK_STREAM|syscall.SOCK_CLOEXEC, 0)
	must(err)
	must(syscall.Bind(socket, &syscall.SockaddrInet4{Port: 18443, Addr: [4]byte{127, 0, 0, 1}}))
	preflight(1, "listener")
	must(syscall.Close(socket))
	preflight(0, "not-staged")
	store := state + "/release-inputs/sha256/"
	must(os.MkdirAll(store, 0700))
	preflight(1, "releaseInputs")
	if source := os.Getenv("K484_STORE"); source != "" {
		files, err := os.ReadDir(source)
		must(err)
		for _, file := range files {
			data, err := os.ReadFile(filepath.Join(source, file.Name()))
			must(err)
			write(store+file.Name(), string(data))
		}
		preflight(0, "digests-verified")
		values, err := os.ReadFile(base + "cilium-values.yaml")
		must(err)
		write(base+"cilium-values.yaml", "substituted")
		rejected := invoke(1, "disposable", "preflight", sel, temp)
		if strings.Contains(rejected, "digests-verified") || !strings.Contains(rejected, `"values"`) {
			t.Fatal(rejected)
		}
		absent(temp + "/probe")
		write(base+"cilium-values.yaml", string(values))
		preflight(0, "digests-verified")
		member := store + "37237f145d8138256ea25ae830f87759255665ff08f8d552fdd8224a5ec032fb"
		original, err := os.ReadFile(member)
		must(err)
		write(member, "substitute")
		preflight(1, "releaseInputs")
		write(member, string(original))
		preflight(0, "digests-verified")
		t.Log("verified, rejected substituted database manifest, restored")
	}
	must(os.Mkdir(state+"/.local", 0700))
	prefix := state + "/.local/sandbox-local."
	write(prefix+"kind.yaml", string(preview.KindConfiguration))
	write(prefix+"kubeconfig", "private-marker")
	invoke(1, "disposable", "preview", sel)
	owner := map[string]any{
		"format": "isolated-local-owner.v1", "consumer": "sandbox", "name": "sandbox-local", "context": "kind-sandbox-local", "dockerContext": "default", "profile": "isolated-network-local", "profileDigest": "sha256:7c3fec90227a128cc6143dcff83e62d3c5cd4a64c1467f046e566575441d89de", "httpsPort": "18443",
		"nonce": "b0d8f12d-42ad-4eea-9303-ffaba205b01b", "phase": "ready", "endpoint": "unix:///private-marker", "incarnation": "b0d8f12d-42ad-4eea-9303-ffaba205b01c", "nodeIds": map[string]any{"sandbox-local-worker": strings.Repeat("a", 64), "sandbox-local-control-plane": strings.Repeat("b", 64)},
	}
	raw, err := json.Marshal(owner)
	must(err)
	write(prefix+"owner.json", string(raw))
	view("health", "matching")
	write(prefix+"owner.json", strings.Replace(string(raw), "unix:///private-marker", "npipe:////./pipe/docker_engine", 1))
	view("health", "matching")
	for _, endpoint := range []string{"unix://", "unix://relative", "unix:///", "unix:///a/../b", "npipe://", "npipe:////./pipe/"} {
		write(prefix+"owner.json", strings.Replace(string(raw), "unix:///private-marker", endpoint, 1))
		invoke(1, "disposable", "preview", sel)
		absent(temp + "/probe")
		write(prefix+"owner.json", string(raw))
		view("health", "matching")
	}
	for _, path := range []string{state + "/.local", prefix + "kubeconfig", prefix + "kind.yaml"} {
		info, err := os.Stat(path)
		must(err)
		must(os.Chmod(path, info.Mode().Perm()|0040))
		invoke(1, "disposable", "preview", sel)
		must(os.Chmod(path, info.Mode().Perm()))
		view("health", "matching")
	}
	write(prefix+"owner.json", "{")
	invoke(1, "disposable", "preview", sel)
	write(prefix+"owner.json", string(raw))
	view("health", "matching")
	write(prefix+"owner.json", string(raw)+strings.Repeat(" ", 16385-len(raw)))
	invoke(1, "disposable", "preview", sel)
	write(prefix+"owner.json", strings.Replace(string(raw), "sandbox", "other", 1))
	invoke(1, "disposable", "preview", sel)
	write(prefix+"owner.json", string(raw))
	view("health", "matching")
	absent(temp + "/probe")
}
