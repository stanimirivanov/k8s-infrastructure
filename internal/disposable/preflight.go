package disposable

import (
	"context"
	"encoding/json"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

const EngineInfoFormat = `{"os":{{json .OSType}},"architecture":{{json .Architecture}},"cpus":{{json .NCPU}},"memory":{{json .MemTotal}},"root":{{json .DockerRootDir}},"version":{{json .ServerVersion}}}`

// InputStatus contains independent results from checked provider declarations
// and the opt-in staged store. An empty ReleaseInputs denotes a refusal.
type InputStatus struct {
	Profile, Network, Values, Database bool
	ReleaseInputs                      string
}

// Host is the observation boundary. An installed adapter must apply the
// selected context, local-only environment and bounded shared process runner.
// This interface provides no acquisition, reservation or mutation operation.
type Host interface {
	Run(context.Context, []string) (string, error)
	AvailableMemory() (int64, error)
	Disk(string) (int64, bool, error)
	StateVacant(Target) bool
	ListenerAvailable(Target) bool
}

type Report struct {
	NodeImage     string            `json:"nodeImage"`
	Cluster       string            `json:"cluster"`
	DockerContext string            `json:"dockerContext"`
	HTTPSPort     int               `json:"httpsPort"`
	Execution     string            `json:"execution"`
	Blockers      map[string]string `json:"blockers"`
	Observed      map[string]any    `json:"observed"`
	Unknowns      map[string]string `json:"unknowns"`
}

func (r Report) check(key, fix string, eligible bool) bool {
	if !eligible {
		r.Blockers[key] = fix
	}
	return eligible
}

func (r Report) disk(host Host, key, path string) bool {
	bytes, inodes, err := host.Disk(path)
	if err != nil {
		return false
	}
	r.Observed[key+"FreeDiskBytes"] = bytes
	return bytes > 0 && inodes
}

// AssessCreation evaluates the selected staged inputs and independent local
// observations. It never uses the private daemon endpoint in the report.
func AssessCreation(ctx context.Context, target Target, inputs InputStatus, host Host) Report {
	report := Report{NodeImage: NodeImage, Cluster: target.Name(), DockerContext: target.DockerContext, HTTPSPort: target.HTTPSPort, Execution: "not-performed", Blockers: map[string]string{}, Observed: map[string]any{
		"nodeCpus": nodeCPUs, "nodeBytes": nodeBytes, "minimumEngine": ReviewedProfile()["minimumEngine"],
	}, Unknowns: map[string]string{
		"upstream": "Check registry access for controller images. Unstaged release files require upstream access.",
		"disk":     "No measured installation disk minimum. Check both volumes and free inodes.",
		"peak":     "Docker stats estimate current usage only. Confirm an idle window for host CPU and bootstrap peaks.",
	}}
	report.check("profile", "Restore the reviewed network profile.", inputs.Profile)
	for _, declaration := range ReleaseDeclarations() {
		checked := map[string]bool{"network": inputs.Network, "values": inputs.Values, "database": inputs.Database}[declaration.Key]
		report.check(declaration.Key, "Restore "+declaration.Name+" from the matching provider revision.", checked)
	}
	if report.check("releaseInputs", "Inspect release-inputs and repeat explicit staging before creation.", inputs.ReleaseInputs == "not-staged" || inputs.ReleaseInputs == "digests-verified") {
		report.Observed["releaseInputs"] = inputs.ReleaseInputs
	}
	if len(report.Blockers) > 0 {
		return report
	}
	available, err := host.AvailableMemory()
	if err == nil {
		report.Observed["hostAvailableBytes"] = available
	}
	report.check("hostMemory", "Check Linux MemAvailable and free RAM for both nodes.", err == nil && available >= nodeBytes)
	report.check("stateDisk", "Check state volume space and inodes.", report.disk(host, "state", target.StateRoot))
	run := func(args ...string) (string, bool) {
		if ctx.Err() != nil {
			return "", false
		}
		result, err := host.Run(ctx, args)
		return strings.TrimSpace(result), err == nil
	}
	kubectl, ok := run("kubectl", "version", "--client", "-o", "json")
	var client struct {
		ClientVersion    struct{ GitVersion string }
		KustomizeVersion string
	}
	report.check("kubectl", "Stage kubectl v1.35.0 with Kustomize v5.7.1 for database rendering.", ok && json.Unmarshal([]byte(kubectl), &client) == nil && client.ClientVersion.GitVersion == "v1.35.0" && client.KustomizeVersion == "v5.7.1")
	kind, ok := run("kind", "version")
	parts := strings.Fields(kind)
	report.check("kind", "Stage kind "+KindVersion+".", ok && len(parts) >= 2 && parts[0] == "kind" && parts[1] == KindVersion)
	helm, ok := run("helm", "version", "--template", "{{.Version}}")
	report.check("helm", "Stage Helm v4.1.4.", ok && helm == "v4.1.4")
	docker, ok := run("docker", "--version")
	report.check("docker", "Install Docker CLI and check PATH.", ok && strings.HasPrefix(docker, "Docker version "))
	report.check("state", "Check for an active operation. Preserve existing state and inspect recovery.", host.StateVacant(target))
	report.check("listener", "Release the selected loopback port or review a new selection.", host.ListenerAvailable(target))
	endpoint, ok := run("docker", "context", "inspect", target.DockerContext, "--format", "{{json .Endpoints.docker.Host}}")
	var socket string
	if !report.check("context", "Select an accessible local Unix Docker context.", ok && json.Unmarshal([]byte(endpoint), &socket) == nil && strings.HasPrefix(socket, "unix:///") && len(socket) > len("unix:///")) {
		return report
	}
	clusters, ok := run("kind", "get", "clusters")
	report.check("target", "Inspect the existing cluster before reuse.", ok && !slices.Contains(strings.Split(clusters, "\n"), target.Name()))
	selectedDocker := func(args ...string) (string, bool) {
		return run(append([]string{"docker", "--context", target.DockerContext}, args...)...)
	}
	names, ok := selectedDocker("ps", "--all", "--format", "{{.Names}}")
	lines := strings.Split(names, "\n")
	report.check("containers", "Inspect conflicting node containers, including stopped nodes.", ok && !slices.Contains(lines, target.Name()+"-control-plane") && !slices.Contains(lines, target.Name()+"-worker"))
	image, ok := selectedDocker("image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", NodeImage)
	report.check("nodeImage", "Stage the exact reviewed kind node image in this context.", ok && image == "linux/amd64")
	info, ok := selectedDocker("info", "--format", EngineInfoFormat)
	engine, valid := parseEngine(info)
	if report.check("engine", "Check the selected Docker server and its version.", ok && valid) {
		report.Observed["engineCpus"] = engine.Cpus
		report.Observed["engineBytes"] = engine.Memory
		report.Observed["dockerVersion"] = engine.Version
		report.check("architecture", "Select Linux amd64 Docker.", engine.OS == "linux" && (engine.Architecture == "amd64" || engine.Architecture == "x86_64"))
		report.check("engineCpu", "Raise Docker CPU allocation to the profile minimum.", engine.Cpus >= minimumEngineCPUs)
		report.check("engineMemory", "Raise Docker RAM allocation to the profile minimum.", engine.Memory >= minimumEngineBytes)
		report.check("dockerDisk", "Check free space and inodes on the local Docker volume.", report.disk(host, "docker", engine.Root))
		usage, ok := selectedDocker("stats", "--no-stream", "--format", "{{.CPUPerc}} {{.MemUsage}}")
		usedCPU, usedMemory, valid := parseUsage(usage)
		if report.check("usage", "Check Docker stats for all running containers.", ok && valid) {
			freeCPU, freeMemory := float64(engine.Cpus)-usedCPU, engine.Memory-usedMemory
			report.Observed["engineFreeCpus"] = freeCPU
			report.Observed["engineFreeBytes"] = freeMemory
			report.check("freeCpu", "Choose an idle window with the requested node CPUs free.", freeCPU >= nodeCPUs)
			report.check("freeMemory", "Free Docker RAM for both node caps.", freeMemory >= nodeBytes)
		}
	}
	return report
}

type engineInfo struct {
	OS, Architecture, Root, Version string
	Cpus, Memory                    int64
}

var versionPattern = regexp.MustCompile(`^[0-9]+\.[0-9]+\.[0-9]+[\w.+-]*$`)

func parseEngine(raw string) (engineInfo, bool) {
	var value engineInfo
	err := json.Unmarshal([]byte(raw), &value)
	return value, err == nil && value.Cpus > 0 && value.Memory > 0 && versionPattern.MatchString(value.Version) && value.Root != "" && value.OS != "" && value.Architecture != ""
}

var usagePattern = regexp.MustCompile(`^(\d+\.\d+)%\s+(\d+(?:\.\d+)?)([KMGT]iB|B) / .+$`)

func parseUsage(raw string) (float64, int64, bool) {
	var cpu float64
	var memory int64
	if raw == "" {
		return 0, 0, true
	}
	for _, line := range strings.Split(raw, "\n") {
		match := usagePattern.FindStringSubmatch(line)
		if len(match) != 4 {
			return 0, 0, false
		}
		c, errCPU := strconv.ParseFloat(match[1], 64)
		m, errMemory := strconv.ParseFloat(match[2], 64)
		power := slices.Index([]string{"B", "KiB", "MiB", "GiB", "TiB"}, match[3])
		bytes := math.Ceil(math.Ldexp(m, 10*power))
		cpu += c / 100
		if errCPU != nil || errMemory != nil || math.IsInf(cpu, 0) || bytes >= float64(math.MaxInt64) || int64(bytes) > math.MaxInt64-memory {
			return 0, 0, false
		}
		memory += int64(bytes)
	}
	return cpu, memory, true
}
