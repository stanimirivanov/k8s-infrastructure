// The installed replay uses only these recorded observations. Any other
// invocation, including an acquisition or mutation, leaves a failure marker.
package main

import (
	"fmt"
	"os"
	"strings"

	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

func main() {
	replies := map[string]string{
		"kubectl version --client -o json":     `{"clientVersion":{"gitVersion":"v1.35.0"},"kustomizeVersion":"v5.7.1"}`,
		"kind version":                         "kind v0.31.0 go1.27 linux/amd64",
		"helm version --template {{.Version}}": "v4.1.4",
		"docker --version":                     "Docker version 29.0.0, build fixture",
		"docker context inspect default --format {{json .Endpoints.docker.Host}}": `"unix:///private-marker"`,
		"kind get clusters": "different",
		"docker --context default ps --all --format {{.Names}}":                                             "unrelated",
		"docker --context default image inspect --format {{.Os}}/{{.Architecture}} " + disposable.NodeImage: "linux/amd64",
		"docker --context default info --format " + disposable.EngineInfoFormat:                             `{"os":"linux","architecture":"amd64","cpus":8,"memory":12884901888,"root":"/","version":"29.0.0"}`,
		"docker --context default stats --no-stream --format {{.CPUPerc}} {{.MemUsage}}":                    "20.00% 2GiB / 12GiB",
	}
	raw, ok := replies[strings.Join(os.Args, " ")]
	home := os.Getenv("HOME")
	if !ok || os.Getenv("DOCKER_CONTEXT") != "default" || os.Getenv("DOCKER_HOST") != "" || os.Getenv("KUBECONFIG") != "/dev/null" || os.Getenv("KIND_EXPERIMENTAL_PROVIDER") != "docker" {
		os.WriteFile(home+"/unexpected", []byte("unexpected command or environment"), 0600)
		os.Exit(1)
	}
	if err := os.WriteFile(home+"/probe", nil, 0600); err != nil {
		os.Exit(1)
	}
	fmt.Println(raw)
}
