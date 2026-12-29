package disposable_test

import (
	"encoding/json"
	"os"
	"strings"
	"testing"

	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

const selection = `version = 1
profile = "isolated-network-local"
consumer = "sandbox"
docker_context = "default"
https_port = 18443
`

func TestSelectionPreview(t *testing.T) {
	target, err := disposable.ParseSelection("/private/selection.toml", []byte(selection))
	if err != nil {
		t.Fatal(err)
	}
	preview := target.Preview(false)
	if preview["cluster"] != "sandbox-local" || preview["context"] != "kind-sandbox-local" || preview["execution"] != "not-performed" || preview["localOwner"] != "absent" || preview["action"] != "up" || preview["kubeconfigReference"] != "/private/.local/sandbox-local.kubeconfig" {
		t.Fatalf("unexpected preview: %+v", preview)
	}
	raw, err := json.Marshal(preview)
	if err != nil {
		t.Fatal(err)
	}
	for _, expected := range []string{`"kind":"Cluster"`, `"apiServerAddress":"127.0.0.1"`, `"hostPort":18443`, `"disableDefaultCNI":true`, `"kubeProxyMode":"none"`, `"cpuMillicores":1750`, `"memoryBytes":3653238784`, `"memoryBytes":12884901888`, `"capacityPolicy":"isolated-kind-allocatable.v1"`} {
		if !strings.Contains(string(raw), expected) {
			t.Errorf("missing %s", expected)
		}
	}
	for _, change := range [][2]string{{"version = 1", "version = true"}, {"version = 1", "version = 2"}, {"sandbox", "perfeng"}, {"sandbox", "invalid.name"}, {"default", "bad/context"}, {"18443", "80"}, {"18443", "65536"}, {"18443", "true"}, {"isolated-network-local", "minimal-demo"}, {"18443", "18443\nexecute = true"}, {"18443", "18443\nconsumer = 'other'"}, {`consumer = "sandbox"`, ""}} {
		if _, err := disposable.ParseSelection("/private/selection.toml", []byte(strings.Replace(selection, change[0], change[1], 1))); err == nil {
			t.Errorf("accepted %q", change[1])
		}
	}
	for _, path := range []string{"selection.toml", "/private/other.toml", "/private/../private/selection.toml", "/private//selection.toml"} {
		if _, err := disposable.ParseSelection(path, []byte(selection)); err == nil {
			t.Errorf("accepted %q", path)
		}
	}
	if _, err := disposable.ParseSelection("/private/selection.toml", []byte(selection+strings.Repeat(" ", 4096))); err == nil {
		t.Error("accepted oversized selection")
	}
}

func TestOwnerPreview(t *testing.T) {
	target, err := disposable.ParseSelection("/private/selection.toml", []byte(selection))
	if err != nil {
		t.Fatal(err)
	}
	companions := []string{"sandbox-local.owner.json", "sandbox-local.kind.yaml", "sandbox-local.kubeconfig"}
	owner := map[string]any{
		"format": "isolated-local-owner.v1", "consumer": "sandbox", "name": "sandbox-local", "context": "kind-sandbox-local", "dockerContext": "default", "profile": "isolated-network-local", "profileDigest": "sha256:7c3fec90227a128cc6143dcff83e62d3c5cd4a64c1467f046e566575441d89de", "httpsPort": "18443",
		"nonce": "b0d8f12d-42ad-4eea-9303-ffaba205b01b", "phase": "ready", "endpoint": "unix:///private-marker", "incarnation": "b0d8f12d-42ad-4eea-9303-ffaba205b01c", "nodeIds": map[string]any{"sandbox-local-worker": strings.Repeat("a", 64), "sandbox-local-control-plane": strings.Repeat("b", 64)},
	}
	config := `apiVersion: kind.x-k8s.io/v1alpha4
kind: Cluster
name: sandbox-local
networking:
  apiServerAddress: 127.0.0.1
  disableDefaultCNI: true
  kubeProxyMode: none
nodes:
- image: kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f
  labels:
    k8s-infrastructure.io/consumer: sandbox
    k8s-infrastructure.io/role: control-plane
  role: control-plane
- extraPortMappings:
  - containerPort: 8443
    hostPort: 18443
    listenAddress: 127.0.0.1
    protocol: TCP
  image: kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f
  labels:
    k8s-infrastructure.io/consumer: sandbox
    k8s-infrastructure.io/role: worker
  role: worker
`
	if _, err := target.ValidateOwner(companions, nil, []byte(config)); err == nil {
		t.Fatal("missing owner")
	}
	if _, err := target.ValidateOwner(companions, owner, make([]byte, 65537)); err == nil {
		t.Fatal("oversize configuration")
	}
	nodes := owner["nodeIds"].(map[string]any)
	worker := nodes["sandbox-local-worker"]
	nodes["sandbox-local-worker"] = nodes["sandbox-local-control-plane"]
	if _, err := target.ValidateOwner(companions, owner, []byte(config)); err == nil {
		t.Fatal("duplicate node identity")
	}
	nodes["sandbox-local-worker"] = worker
	matching, err := target.ValidateOwner(companions, owner, []byte(config))
	if err != nil || !matching {
		t.Fatalf("matching owner refused: %v", err)
	}
	output, _ := json.Marshal(target.Preview(matching))
	if !strings.Contains(string(output), `"localOwner":"matching"`) || !strings.Contains(string(output), `"action":"health"`) || strings.Contains(string(output), "private-marker") {
		t.Fatal(string(output))
	}
	for key, value := range map[string]any{"profileDigest": "stale", "dockerContext": "other", "httpsPort": "19443", "phase": "creating", "endpoint": "tcp://private-marker", "nonce": 4, "incarnation": "unknown", "nodeIds": map[string]any{"other": strings.Repeat("a", 64)}} {
		original := owner[key]
		owner[key] = value
		if match, err := target.ValidateOwner(companions, owner, []byte(config)); err == nil || match {
			t.Errorf("accepted altered %s", key)
		}
		owner[key] = original
	}
	for _, names := range [][]string{companions[:2], append(append([]string{}, companions...), "other")} {
		if match, err := target.ValidateOwner(names, owner, []byte(config)); err == nil || match {
			t.Error("accepted partial or conflicting state")
		}
	}
	if match, err := target.ValidateOwner(companions, owner, []byte(strings.Replace(config, "18443", "19443", 1))); err == nil || match {
		t.Error("accepted altered config")
	}
	if match, err := target.ValidateOwner(nil, nil, nil); err != nil || match {
		t.Fatalf("absent ownership refused: %v", err)
	}
}

func TestPrivatePreview(t *testing.T) {
	root := t.TempDir()
	if err := os.Chmod(root, 0700); err != nil {
		t.Fatal(err)
	}
	path := root + "/selection.toml"
	if err := os.WriteFile(path, []byte(selection), 0600); err != nil {
		t.Fatal(err)
	}
	if p, err := disposable.Preview(path); err != nil || p["action"] != "up" {
		t.Fatal(p, err)
	}
	link := t.TempDir() + "/link"
	if err := os.Symlink(root, link); err != nil {
		t.Fatal(err)
	}
	if _, err := disposable.Preview(link + "/selection.toml"); err == nil {
		t.Fatal("redirect accepted")
	}
}
