// Package cli defines the argument and output contract of the Go provider candidate.
package cli

import (
	"encoding/json"
	"fmt"
	"io"
	"path/filepath"
	"slices"
	"strings"

	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

const guide = `Discover laptop Kubernetes targets without accessing them.

Choose the owner before operating a target:
  Disposable       disposable preview /absolute/path/selection.toml
                   disposable preflight SELECTION CHECKOUT reads the local host.
                   disposable stage SELECTION CHECKOUT --execute is unavailable.
  Rehearsal        preview describes historical OpenTofu targets only.
  Base             Local kind lifecycle (docs/local-kind.md).
  Registered       See docs/registered-kind-targets.md.
  Retained         Review evidence first (docs/retained-profile-transition.md).
  Consumer-pinned  Use the environment's immutable provider selection.

This Go candidate supports disposable preview, preflight and historical rehearsal preview. Other operations
require their corresponding reviewed Go conversion before use.
`

// Operations supplies independently qualified disposable routes. The Go
// candidate leaves a route unavailable until its complete adapter is present.
type Operations struct {
	Preview   func(string) (map[string]any, error)
	Preflight func(string, string) (disposable.Report, error)
}

func Run(args []string, out, stderr io.Writer, operations Operations) int {
	if len(args) == 0 || len(args) == 1 && isHelp(args[0]) {
		fmt.Fprint(out, guide)
		return 0
	}
	switch args[0] {
	case "preview":
		return rehearsal(args[1:], out, stderr)
	case "disposable":
		if len(args) == 2 && isHelp(args[1]) {
			fmt.Fprintln(out, "disposable preview SELECTION | preflight SELECTION CHECKOUT | stage SELECTION CHECKOUT --execute")
			return 0
		}
		request, valid := parseDisposable(args[1:])
		if !valid {
			return usage(stderr)
		}
		return dispatchDisposable(request, out, stderr, operations)
	case "register", "bootstrap", "plan", "apply", "plan-destroy", "destroy", "verify":
		if !validRegistered(args[0], args[1:]) {
			return usage(stderr)
		}
		return unavailable(stderr)
	default:
		return usage(stderr)
	}
}

type disposableRequest struct {
	action, selection, checkout string
}

func parseDisposable(args []string) (disposableRequest, bool) {
	var positionals []string
	execute := false
	for _, arg := range args {
		if arg == "--execute" && !execute {
			execute = true
		} else if strings.HasPrefix(arg, "-") {
			return disposableRequest{}, false
		} else {
			positionals = append(positionals, arg)
		}
	}
	if len(positionals) < 2 {
		return disposableRequest{}, false
	}
	request := disposableRequest{action: positionals[0], selection: positionals[1]}
	switch positionals[0] {
	case "preview":
		return request, len(positionals) == 2 && !execute
	case "preflight", "stage":
		if len(positionals) != 3 || !filepath.IsAbs(positionals[2]) {
			return disposableRequest{}, false
		}
		request.checkout = positionals[2]
		return request, execute == (positionals[0] == "stage")
	default:
		return disposableRequest{}, false
	}
}

func dispatchDisposable(request disposableRequest, out, stderr io.Writer, operations Operations) int {
	var result any
	var err error
	code := 0
	switch {
	case request.action == "preview" && operations.Preview != nil:
		result, err = operations.Preview(request.selection)
	case request.action == "preflight" && operations.Preflight != nil:
		report, failure := operations.Preflight(request.selection, request.checkout)
		result, err = report, failure
		if len(report.Blockers) != 0 {
			code = 1
		}
	default:
		return unavailable(stderr)
	}
	if err != nil {
		fmt.Fprintln(stderr, "Check the private selection and retained state before retrying.")
		return 1
	}
	encoder := json.NewEncoder(out)
	encoder.SetIndent("", "  ")
	if encoder.Encode(result) != nil {
		return 1
	}
	return code
}

func validRegistered(command string, args []string) bool {
	want := map[string]int{"register": 3, "bootstrap": 2, "plan": 2, "plan-destroy": 2, "apply": 5, "destroy": 5, "verify": 2}[command]
	provider := false
	positionals := 0
	for i := 0; i < len(args); i++ {
		arg := args[i]
		if !strings.HasPrefix(arg, "-") {
			positionals++
			continue
		}
		name, value, inline := strings.Cut(arg, "=")
		if name != "--provider" || provider {
			return false
		}
		if !inline {
			i++
			if i >= len(args) || strings.HasPrefix(args[i], "-") {
				return false
			}
			value = args[i]
		}
		if value == "" {
			return false
		}
		provider = true
	}
	return provider && positionals == want
}

func unavailable(stderr io.Writer) int {
	fmt.Fprintln(stderr, "Operation unavailable in the Go candidate; see the provider migration guide.")
	return 1
}
func usage(stderr io.Writer) int {
	fmt.Fprintln(stderr, "error: invalid arguments; use --help")
	return 2
}
func isHelp(s string) bool { return s == "--help" || s == "-h" }

func rehearsal(args []string, out, stderr io.Writer) int {
	actions := []string{"preflight", "observe", "plan-create", "apply-create", "plan-repeat", "bootstrap", "plan-destroy", "apply-destroy", "recover"}
	if len(args) == 1 && isHelp(args[0]) {
		fmt.Fprintln(out, "preview ACTION [--profile pilot|retained-434] [--plan-sha256 VALUE] [--expected-cluster-uid VALUE]")
		return 0
	}
	action := ""
	profile := "pilot"
	seen := map[string]bool{}
	for i := 0; i < len(args); i++ {
		arg := args[i]
		if !strings.HasPrefix(arg, "-") {
			if action != "" || !slices.Contains(actions, arg) {
				return usage(stderr)
			}
			action = arg
			continue
		}
		name, value, inline := strings.Cut(arg, "=")
		if !slices.Contains([]string{"--profile", "--plan-sha256", "--expected-cluster-uid"}, name) || seen[name] {
			return usage(stderr)
		}
		seen[name] = true
		if !inline {
			i++
			if i >= len(args) || strings.HasPrefix(args[i], "-") {
				return usage(stderr)
			}
			value = args[i]
		}
		if name == "--profile" {
			profile = value
		}
	}
	if action == "" || !slices.Contains([]string{"pilot", "retained-434"}, profile) {
		return usage(stderr)
	}
	name := "perfeng-iac-pilot-74"
	if profile == "retained-434" {
		if action == "plan-destroy" || action == "apply-destroy" {
			fmt.Fprintln(out, "Retirement of this retained profile requires a separate workflow.")
			return 1
		}
		name = "perfeng-retained-434"
	}
	fmt.Fprintf(out, "Offline preview %s on %s using the laptop's default Docker daemon.\n", action, name)
	return 0
}
