package verify

import (
	"bytes"
	"context"
	"crypto/sha256"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func TestOfflineRendering(t *testing.T) {
	home := t.TempDir()
	store := os.Getenv("K484_STORE")
	if !filepath.IsAbs(store) {
		t.Fatal("need staged store")
	}
	tools := os.Getenv("K484_TOOLS")
	if !filepath.IsAbs(tools) {
		t.Fatal("need staged renderers")
	}
	helm := tools + "/helm"
	verified(t, helm, "210d576a6dc04b7864af4b5d9a5af58860bbc03d19174ffeddbd29d01d1b59a9")
	run := renderer(t, home)

	verified(t, root+"addons/resource-metrics/release.json", "454a84fb266d853bddc73995a4d2df0b9ae0d43a7c83ce850838caaeb56aefc0")
	chart := root + "charts/resource-metrics"
	values := root + "addons/resource-metrics/render-values.yaml"
	run(helm, "lint", chart, "--strict", "-f", values)
	metrics := run(helm, "template", "resource-metrics", chart, "--namespace", "monitoring", "--kube-version", "1.35.0", "-f", values)
	checkRender(t, metrics, "66a167d8b2a9443a03f0bd32e3cc7b8b32b290417e8267004cb8e9e2f621248a", "allowPrivilegeEscalation: false", "allowPrivilegeEscalation: true")

	const cilium = "0805a5273118c436c9772bb9566d87ec558d8b25cc2ce5dc32918ecdd36f2c7c"
	write := func(name string, data []byte) {
		if err := os.WriteFile(home+"/"+name, data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	write("cilium.tgz", verified(t, store+"/"+cilium, cilium))
	network := run(helm, "template", "cilium", home+"/cilium.tgz", "--namespace", "kube-system", "--kube-version", "1.35.0", "--values", root+"clusters/local-kind/isolated-network-local/cilium-values.yaml", "--set-string", "k8sServiceHost=192.0.2.1")
	checkRender(t, network, "68a54d8cfbbc61195e8a8c0bb6847d6682e461f56a30b2646c1ccb0475896a87", "kind: DaemonSet", "kind: Secret")

	// Only this reviewed overlay references the local stream. Never pass a
	// changed resource path or plugin configuration to Kustomize.
	write("kustomization.yaml", verified(t, root+"src/k8s_infrastructure_provider/assets/database/base/kustomization.yaml", "fb5c4db81c40b87806c6bc36933a6abfbfb8d8144f07daa69445187dda1fb9a6"))
	var controllers bytes.Buffer
	for _, digest := range []string{
		"e03b668ec8675214af6b0a671699d088f2601fa3878e0dbe1b41d3feafd1879f",
		"37237f145d8138256ea25ae830f87759255665ff08f8d552fdd8224a5ec032fb",
		"8f377ff4a7d0d3f74fc64b0f7ac4f449fc38ca9e83a40107cca2f9315a9bd920",
	} {
		controllers.WriteString("\n---\n")
		controllers.Write(verified(t, store+"/"+digest, digest))
	}
	write("controllers.yaml", controllers.Bytes())
	database := kustomize(t, home)
	checkRender(t, database, "ed38d86798c345dd4c63f5a2e2466df97a6ecee8dc530324daa4681da5eb89a2", "@sha256:", "@unverified:")
}

func checkRender(t *testing.T, raw []byte, digest, from, to string) {
	t.Helper()
	changed := bytes.Replace(raw, []byte(from), []byte(to), 1)
	if bytes.Equal(raw, changed) || matches(changed, digest) || !matches(raw, digest) {
		t.Fatalf("unexpected render or ineffective control for %q (%x)", from, sha256.Sum256(raw))
	}
}

func renderer(t *testing.T, home string) func(string, ...string) []byte {
	return func(tool string, args ...string) []byte {
		t.Helper()
		ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
		defer cancel()
		cmd := exec.CommandContext(ctx, tool, args...)
		cmd.Env = []string{"HOME=" + home, "PATH=", "KUBECONFIG=/dev/null"}
		output, err := cmd.Output()
		if err != nil {
			t.Fatal(filepath.Base(tool), args[0], err)
		}
		return output
	}
}

func kustomize(t *testing.T, dir string) []byte {
	tools := os.Getenv("K484_TOOLS")
	if !filepath.IsAbs(tools) {
		t.Fatal("need staged renderers")
	}
	kubectl := tools + "/kubectl"
	verified(t, kubectl, "a2e984a18a0c063279d692533031c1eff93a262afcc0afdc517375432d060989")
	return renderer(t, dir)(kubectl, "kustomize", dir, "--network=false", "--enable-alpha-plugins=false", "--enable-helm=false", "--load-restrictor=LoadRestrictionsRootOnly")
}
