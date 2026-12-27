package disposable

import (
	"encoding/json"
	"errors"
	"regexp"
	"sort"
)

// ReleaseDeclaration is the provider's reviewed input policy. The shared
// verifier must check these exact bytes before opening them for interpretation.
type ReleaseDeclaration struct {
	Key    string
	Name   string
	Digest string
}

func ReleaseDeclarations() []ReleaseDeclaration {
	return []ReleaseDeclaration{
		{"network", "releases.json", "adc99e85431a74a89d6f3891691f87735a6aa18e4493fb8269acde7528ac65dc"},
		{"values", "cilium-values.yaml", "86c8843744e42235a9e86238506292937c547ea3b15a17bd79faf72bd4100487"},
		{"database", "database/releases.json", "6d6d31334298c3dc85c3f4137247b1c3925ef0db19cd67e7fdcb187da22b9846"},
	}
}

// ReleaseMember is one stageable asset and its owner-selected maximum.
type ReleaseMember struct {
	Digest   string
	MaxBytes int64
}
type releasePin struct {
	Digest string `json:"sha256"`
}

var digestPattern = regexp.MustCompile(`^[0-9a-f]{64}$`)

// ReleaseMembers selects the staged assets described by the verified network
// and database declarations. Call only with snapshots from the shared verifier.
func ReleaseMembers(network, database []byte) ([]ReleaseMember, error) {
	invalid := errors.New("invalid reviewed release declarations")
	var n struct {
		Cilium     releasePin
		Gateway    releasePin
		CiliumCRDs []releasePin
	}
	var d struct{ Assets map[string]releasePin }
	if err := json.Unmarshal(network, &n); err != nil {
		return nil, invalid
	}
	if err := json.Unmarshal(database, &d); err != nil {
		return nil, invalid
	}
	if len(n.CiliumCRDs) == 0 || len(d.Assets) == 0 {
		return nil, invalid
	}
	var members []ReleaseMember
	seen := map[string]bool{}
	add := func(pin releasePin, limit int64) error {
		if !digestPattern.MatchString(pin.Digest) || seen[pin.Digest] {
			return invalid
		}
		seen[pin.Digest] = true
		members = append(members, ReleaseMember{pin.Digest, limit})
		return nil
	}
	networkPins := append([]releasePin{n.Cilium, n.Gateway}, n.CiliumCRDs...)
	for _, pin := range networkPins {
		if err := add(pin, 32*1024*1024); err != nil {
			return nil, err
		}
	}
	var names []string
	for name := range d.Assets {
		if name != "kind-storage" {
			names = append(names, name)
		}
	}
	sort.Strings(names)
	for _, name := range names {
		if err := add(d.Assets[name], 16*1024*1024); err != nil {
			return nil, err
		}
	}
	return members, nil
}
