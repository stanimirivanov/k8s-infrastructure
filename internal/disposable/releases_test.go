package disposable_test

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

func TestReviewedReleaseSelection(t *testing.T) {
	root := filepath.Join("..", "..", "clusters", "local-kind", "isolated-network-local")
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
