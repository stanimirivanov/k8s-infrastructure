package disposable

import (
	"bytes"
	"errors"
	"io"
	"path"
	"reflect"
	"regexp"
	"sort"
	"strings"

	"gopkg.in/yaml.v3"
)

var uuidPattern = regexp.MustCompile(`(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
var nodePattern = regexp.MustCompile(`^[0-9a-f]{64}$`)

// ValidateOwner interprets the complete bounded, custody-checked state names,
// strict JSON object and retained kind configuration. The caller must never
// disclose or read kubeconfig contents for the preview.
func (t Target) ValidateOwner(names []string, owner map[string]any, configuration []byte) (bool, error) {
	invalid := errors.New("inspect the original owner and recovery guide before retrying")
	if len(names) == 0 && owner == nil && len(configuration) == 0 {
		return false, nil
	}
	expected := []string{t.StateName("kind.yaml"), t.StateName("kubeconfig"), t.StateName("owner.json")}
	actual := append([]string(nil), names...)
	sort.Strings(actual)
	if !reflect.DeepEqual(actual, expected) {
		return false, invalid
	}
	identity := t.identity()
	if len(owner) != len(identity)+5 {
		return false, invalid
	}
	for key, value := range identity {
		if owner[key] != value {
			return false, invalid
		}
	}
	nonce, nOK := owner["nonce"].(string)
	incarnation, iOK := owner["incarnation"].(string)
	endpoint, eOK := owner["endpoint"].(string)
	if owner["phase"] != "ready" || !nOK || !iOK || !eOK || !uuidPattern.MatchString(nonce) || !uuidPattern.MatchString(incarnation) || !(localSocket(endpoint) || localPipe.MatchString(endpoint)) {
		return false, invalid
	}
	nodes, ok := owner["nodeIds"].(map[string]any)
	if !ok || len(nodes) != 2 {
		return false, invalid
	}
	worker, wOK := nodes[t.Name()+"-worker"].(string)
	control, cOK := nodes[t.Name()+"-control-plane"].(string)
	if !wOK || !cOK || worker == control || !nodePattern.MatchString(worker) || !nodePattern.MatchString(control) {
		return false, invalid
	}
	if !matchesYAML(configuration, t.configuration()) {
		return false, invalid
	}
	return true, nil
}

func matchesYAML(raw []byte, expected map[string]any) bool {
	if len(raw) > 65536 {
		return false
	}
	decoder := yaml.NewDecoder(bytes.NewReader(raw))
	var value map[string]any
	if err := decoder.Decode(&value); err != nil || !reflect.DeepEqual(value, expected) {
		return false
	}
	var extra any
	return decoder.Decode(&extra) == io.EOF
}

// Retained owners can name a local Windows pipe. Linux preflight only
// accepts a Unix socket. Neither check opens or resolves the endpoint.
var localPipe = regexp.MustCompile(`^npipe:////[.]/pipe/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*$`)

func localSocket(endpoint string) bool {
	socket, ok := strings.CutPrefix(endpoint, "unix://")
	return ok && path.IsAbs(socket) && socket != "/" && path.Clean(socket) == socket &&
		!strings.ContainsAny(socket, "\x00\r\n?#") && strings.TrimSpace(socket) == socket
}
