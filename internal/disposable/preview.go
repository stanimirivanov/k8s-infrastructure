// Package disposable owns the provider's reviewed disposable profile and
// interprets checked local inputs. Custody and strict JSON belong to the shared module.
package disposable

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"path/filepath"
	"regexp"
	"strconv"

	"github.com/pelletier/go-toml/v2"
)

const (
	Profile        = "isolated-network-local"
	NodeImage      = "kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f"
	KindVersion    = "v0.31.0"
	SelectionLimit = 4096
	gib            = 1024 * 1024 * 1024

	minimumEngineCPUs  = 4
	minimumEngineBytes = 12 * gib
	controlPlaneCPUs   = 2
	controlPlaneBytes  = 4 * gib
	workerCPUs         = 2
	workerBytes        = 4 * gib
	nodeCPUs           = controlPlaneCPUs + workerCPUs
	nodeBytes          = controlPlaneBytes + workerBytes
)

var consumerPattern = regexp.MustCompile(`^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$`)
var contextPattern = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$`)

// Target is the validated version 1 selection. The caller must establish
// private file custody before passing the selection bytes to ParseSelection.
type Target struct {
	Consumer      string
	DockerContext string
	StateRoot     string
	HTTPSPort     int
}

func ParseSelection(path string, raw []byte) (Target, error) {
	invalid := errors.New("check the absolute selection path, private permissions and version 1 fields")
	if !filepath.IsAbs(path) || filepath.Clean(path) != path || filepath.Base(path) != "selection.toml" || len(raw) > SelectionLimit {
		return Target{}, invalid
	}
	var fields map[string]any
	if err := toml.Unmarshal(raw, &fields); err != nil || len(fields) != 5 {
		return Target{}, invalid
	}
	version, vOK := fields["version"].(int64)
	consumer, cOK := fields["consumer"].(string)
	docker, dOK := fields["docker_context"].(string)
	port, pOK := fields["https_port"].(int64)
	if !vOK || version != 1 || fields["profile"] != Profile || !cOK || !dOK || !pOK || port < 1024 || port > 65535 || len(consumer) > 32 || !consumerPattern.MatchString(consumer) || consumer == "perfeng" || consumer == "perfeng-local" || !contextPattern.MatchString(docker) {
		return Target{}, invalid
	}
	return Target{Consumer: consumer, DockerContext: docker, StateRoot: filepath.Dir(path), HTTPSPort: int(port)}, nil
}

func (t Target) Name() string                   { return t.Consumer + "-local" }
func (t Target) Context() string                { return "kind-" + t.Name() }
func (t Target) StateName(suffix string) string { return t.Name() + "." + suffix }

func ReviewedProfile() map[string]any {
	return map[string]any{
		"version":       1,
		"profile":       Profile,
		"kindVersion":   KindVersion,
		"nodeImage":     NodeImage,
		"minimumEngine": map[string]any{"cpus": minimumEngineCPUs, "memoryBytes": minimumEngineBytes},
		"nodes": map[string]any{
			"control-plane": map[string]any{"cpus": controlPlaneCPUs, "memoryBytes": controlPlaneBytes},
			"worker":        map[string]any{"cpus": workerCPUs, "memoryBytes": workerBytes},
		},
	}
}

// ValidateProfile checks the selected checkout's bounded profile against the
// independent compiled provider policy before it may be used for preflight.
func ValidateProfile(raw []byte) error {
	if !matchesYAML(raw, ReviewedProfile()) {
		return errors.New("restore the reviewed network profile")
	}
	return nil
}

func (t Target) configuration() map[string]any {
	nodes := []any{}
	for _, role := range []string{"control-plane", "worker"} {
		node := map[string]any{
			"role":  role,
			"image": NodeImage,
			"labels": map[string]any{
				"k8s-infrastructure.io/consumer": t.Consumer,
				"k8s-infrastructure.io/role":     role,
			},
		}
		if role == "worker" {
			node["extraPortMappings"] = []any{map[string]any{
				"containerPort": 8443,
				"hostPort":      t.HTTPSPort,
				"listenAddress": "127.0.0.1",
				"protocol":      "TCP",
			}}
		}
		nodes = append(nodes, node)
	}
	return map[string]any{
		"kind":       "Cluster",
		"apiVersion": "kind.x-k8s.io/v1alpha4",
		"name":       t.Name(),
		"networking": map[string]any{"apiServerAddress": "127.0.0.1", "disableDefaultCNI": true, "kubeProxyMode": "none"},
		"nodes":      nodes,
	}
}

func (t Target) identity() map[string]string {
	encoded, _ := json.Marshal(ReviewedProfile()) // Maps contain only reviewed literals.
	return map[string]string{
		"format":        "isolated-local-owner.v1",
		"consumer":      t.Consumer,
		"name":          t.Name(),
		"context":       t.Context(),
		"dockerContext": t.DockerContext,
		"profile":       Profile,
		"profileDigest": fmt.Sprintf("sha256:%x", sha256.Sum256(encoded)),
		"httpsPort":     strconv.Itoa(t.HTTPSPort),
	}
}

// Preview describes a local decision after the owner has been checked.
// matching is true only after successful validation of all owner companions.
func (t Target) Preview(matching bool) map[string]any {
	action, owner, mutation := "up", "absent", "Create only the absent named cluster and reserve private identity files; bound owned nodes; inspect/backup/update private kubelet configs and restart kubelets to correct allocatable before readiness"
	if matching {
		action, owner, mutation = "health", "matching", "Observe owned cluster identity, readiness and capacity; no desired-state mutation"
	}
	envelope := map[string]int{"cpuMillicores": 1750, "memoryBytes": 3484 * 1024 * 1024}
	return map[string]any{
		"action":              action,
		"consumer":            t.Consumer,
		"cluster":             t.Name(),
		"context":             t.Context(),
		"dockerContext":       t.DockerContext,
		"kubeconfigReference": filepath.Join(t.StateRoot, ".local", t.StateName("kubeconfig")),
		"kindConfiguration":   t.configuration(),
		"resourceBudgets":     ReviewedProfile(),
		"capacityPolicy":      "isolated-kind-allocatable.v1",
		"schedulerEnvelopes":  map[string]any{"control-plane": envelope, "worker": envelope},
		"mutations":           mutation,
		"execution":           "not-performed",
		"localOwner":          owner,
	}
}
