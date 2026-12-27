// Package cli defines the argument and output contract of the Go provider candidate.
package cli

import (
	"fmt"
	"io"
	"slices"
	"strings"
)

const guide = `Discover laptop Kubernetes targets without accessing them.

Choose the owner before operating a target:
  Disposable       disposable preview /absolute/path/selection.toml
                   disposable preflight SELECTION CHECKOUT reads the local host.
                   disposable stage SELECTION CHECKOUT --execute stages release inputs.
  Rehearsal        preview describes historical OpenTofu targets only.
  Base             Local kind lifecycle (docs/local-kind.md).
  Registered       See docs/registered-kind-targets.md.
  Retained         Review evidence first (docs/retained-profile-transition.md).
  Consumer-pinned  Use the environment's immutable provider selection.

This Go candidate supports historical rehearsal preview. Other operations
require their corresponding reviewed Go conversion before use.
`

func Run(args []string, out, stderr io.Writer) int {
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
		if len(args) < 2 || !slices.Contains([]string{"preview", "preflight", "stage"}, args[1]) {
			return usage(stderr)
		}
		return unavailable(stderr)
	case "register", "bootstrap", "plan", "apply", "plan-destroy", "destroy", "verify":
		return unavailable(stderr)
	default:
		return usage(stderr)
	}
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
