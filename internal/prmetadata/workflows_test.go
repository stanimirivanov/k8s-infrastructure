package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"testing"

	"github.com/pelletier/go-toml/v2"
	"gopkg.in/yaml.v3"
)

type registeredStep struct{ Kind, Command, SHA256 string }

// Match the existing inventory encoding (sorted JSON with spaced
// separators). JSON strings can themselves contain commas and colons.
func fingerprint(contract map[string]any) string {
	var compact bytes.Buffer
	enc := json.NewEncoder(&compact)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(contract); err != nil {
		panic(err)
	}
	quoted, escape := false, false
	h := sha256.New()
	for _, c := range bytes.TrimSpace(compact.Bytes()) {
		h.Write([]byte{c})
		if escape {
			escape = false
			continue
		}
		if quoted && c == '\\' {
			escape = true
		}
		if c == '"' {
			quoted = !quoted
		}
		if !quoted && (c == ',' || c == ':') {
			h.Write([]byte{' '})
		}
	}
	return fmt.Sprintf("%x", h.Sum(nil))
}

func TestWorkflowInventory(t *testing.T) {
	raw, err := os.ReadFile("../../harness/manifest.toml")
	if err != nil {
		t.Fatal(err)
	}
	var manifest struct {
		Inventory struct {
			CI map[string]map[string]registeredStep
		}
	}
	if err := toml.Unmarshal(raw, &manifest); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"pr-metadata", "provider-go", "validate"} {
		path := ".github/workflows/" + name + ".yml"
		approved := manifest.Inventory.CI[path]
		raw, err := os.ReadFile("../../" + path)
		if err != nil {
			t.Fatal(err)
		}
		var workflow struct {
			Jobs map[string]struct{ Steps []map[string]any }
		}
		if err := yaml.Unmarshal(raw, &workflow); err != nil {
			t.Fatal(err)
		}
		for job, record := range workflow.Jobs {
			for _, step := range record.Steps {
				label, _ := step["name"].(string)
				delete(step, "name")
				cmd, uses := step["uses"].(string)
				if !uses {
					cmd = step["run"].(string)
				}
				if label == "" {
					label, _, _ = strings.Cut(cmd, "@")
				}
				key := job + " / " + label
				pin, ok := approved[key]
				digest := fingerprint(step)
				first, _, _ := strings.Cut(cmd, "\n")
				if !ok || pin.Command != first || pin.SHA256 != digest || uses != (pin.Kind == "declarative") {
					t.Errorf("%s %q %q %s", path, key, first, digest)
				}
				delete(approved, key)
			}
		}
		if len(approved) != 0 {
			t.Errorf("%s has obsolete steps %v", path, approved)
		}
	}
}
