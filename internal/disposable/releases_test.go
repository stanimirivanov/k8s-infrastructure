package disposable_test

import (
	"crypto/sha256"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

func TestReviewedReleaseSelection(t *testing.T) {
	root := filepath.Join("..", "..", "clusters", "local-kind", "isolated-network-local")
	profile, err := os.ReadFile(filepath.Join(root, "profile.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	if err := disposable.ValidateProfile(profile); err != nil {
		t.Fatal(err)
	}
	if err := disposable.ValidateProfile([]byte(strings.Replace(string(profile), "v0.31.0", "v0.30.0", 1))); err == nil {
		t.Fatal("accepted changed profile")
	}
	for _, declaration := range disposable.ReleaseDeclarations() {
		data, err := os.ReadFile(filepath.Join(root, declaration.Name))
		if err != nil {
			t.Fatal(err)
		}
		if fmt.Sprintf("%x", sha256.Sum256(data)) != declaration.Digest {
			t.Errorf("reviewed digest differs for %s", declaration.Name)
		}
	}
	network, err := os.ReadFile(filepath.Join(root, "releases.json"))
	if err != nil {
		t.Fatal(err)
	}
	database, err := os.ReadFile(filepath.Join(root, "database", "releases.json"))
	if err != nil {
		t.Fatal(err)
	}
	members, err := disposable.ReleaseMembers(network, database)
	if err != nil {
		t.Fatal(err)
	}
	if len(members) != 27 {
		t.Fatalf("members %d, want 27", len(members))
	}
	found := map[string]int64{}
	for _, member := range members {
		if _, exists := found[member.Digest]; exists {
			t.Fatal("duplicate digest")
		}
		found[member.Digest] = member.MaxBytes
	}
	if found["0805a5273118c436c9772bb9566d87ec558d8b25cc2ce5dc32918ecdd36f2c7c"] != 32*1024*1024 || found["37237f145d8138256ea25ae830f87759255665ff08f8d552fdd8224a5ec032fb"] != 16*1024*1024 {
		t.Error("selected asset bounds differ")
	}
	if _, ok := found["6b6c4ff9b43c288a3c46617aebf2d658991c7dffd6f507c251c003d57d9402c6"]; ok {
		t.Error("kind-storage is not a staged manifest")
	}
}

func TestIncompleteStoreStopsBeforeHost(t *testing.T) {
	root := t.TempDir()
	if err := os.Chmod(root, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(root+"/selection.toml", []byte(selection), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(root+"/release-inputs", 0700); err != nil {
		t.Fatal(err)
	}
	checkout := providerCheckout(t)
	report, err := disposable.Preflight(root+"/selection.toml", checkout)
	if err != nil || len(report.Blockers) != 1 || report.Blockers["releaseInputs"] == "" || report.Observed["hostAvailableBytes"] != nil {
		t.Fatal(report, err)
	}
}

func providerCheckout(t *testing.T) string {
	t.Helper()
	root := t.TempDir()
	const prefix = "clusters/local-kind/isolated-network-local/"
	if err := os.Chmod(root, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(root+"/"+prefix+"database", 0700); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"profile.yaml", "releases.json", "database/releases.json", "cilium-values.yaml"} {
		raw, err := os.ReadFile("../../" + prefix + name)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(root+"/"+prefix+name, raw, 0600); err != nil {
			t.Fatal(err)
		}
	}
	return root
}

func TestInvalidReleaseDeclarations(t *testing.T) {
	const base = "../../clusters/local-kind/isolated-network-local/"
	network, err := os.ReadFile(base + "releases.json")
	if err != nil {
		t.Fatal(err)
	}
	database, err := os.ReadFile(base + "database/releases.json")
	if err != nil {
		t.Fatal(err)
	}
	for _, pair := range [][2][]byte{
		{nil, database}, {network, nil}, {[]byte("{}"), database},
		{[]byte(`{"ciliumCRDs":[{}]}`), database},
		{network, []byte(`{"assets":{"cnpg":{"sha256":"0805a5273118c436c9772bb9566d87ec558d8b25cc2ce5dc32918ecdd36f2c7c"}}}`)},
	} {
		if members, err := disposable.ReleaseMembers(pair[0], pair[1]); err == nil || len(members) != 0 {
			t.Fatal("accepted incomplete or duplicate release")
		}
	}
	if members, err := disposable.ReleaseMembers(network, database); err != nil || len(members) != 27 {
		t.Fatal("restored declarations", err)
	}
}
