# Go provider candidate

## TL;DR

The Go provider CLI is being developed under [K1](https://github.com/stanimirivanov/k8s-infrastructure/issues/484) for Linux amd64. Discovery, rehearsal preview and disposable preview need no native tools or cluster access. Disposable preflight reads the host and a selected provider checkout.

## Build and inspect

Use Go 1.27.3 with reviewed dependency bytes in the build cache. From the repository module root, set `GOWORK=off`, `GOTOOLCHAIN=local`, and `GOPROXY=off` and run the following gates.

```text
go mod verify
go vet ./...
go test -count=1 ./...
go test -race -count=1 ./...
go build -trimpath -o /absolute/private/build/k8s-infrastructure ./cmd/k8s-infrastructure
```

Run the built executable outside the checkout with a PATH containing no native tools. With no arguments it lists the owners. `preview observe` prints the historical pilot description. `preview apply-destroy --profile retained-434` refuses retirement. These commands do not observe or change a target.

## Disposable input contract

The version 1 `selection.toml` is limited to 4 KiB and has exactly the fields below. The selection root is dedicated, mode 0700, and the file is private, mode 0600. Both must be owned by the operator and free of redirects. No implicit profile, state root, consumer, context, or listener is allowed.

```toml
version = 1
profile = "isolated-network-local"
consumer = "sandbox"
docker_context = "default"
https_port = 18443
```

`disposable preview SELECTION` reads only the selection and local owner companions. It describes `up` for absent state and `health` for a complete matching owner. Any ambiguous, incomplete, or conflicting owner is refused. The preview has no host calls and reports `execution: not-performed`.

`disposable preflight SELECTION CHECKOUT` additionally checks the reviewed profile and release declarations, each member of the opt-in release-input store, host prerequisites, listener, and selected local Docker context. An absent store reports `not-staged`. A selected incomplete or corrupted store is a blocker. Preflight cannot acquire files or reserve a cluster. Unsupported state-changing routes remain unavailable.

Use absolute canonical paths. The selected checkout must contain the reviewed files under `clusters/local-kind/isolated-network-local`. Use a private extract of the reviewed Git archive with a restrictive umask if your checkout permits group writes. The SDK rejects writable shared paths. Leave operator files and their permissions untouched.

For a staged run, the selection directory contains `release-inputs/sha256/<lowercase digest>` with private directories and single-link mode-0600 files. The network limit is 32 MiB per file. Database manifests have a 16 MiB limit. The provider verifies all 27 files on every invocation. It rejects a broken selection, profile or selected store before starting commands. Restore the original reviewed bytes and retry. Never remove a damaged store to make a preflight pass.

Preflight checks Linux memory, disk, free inodes, the state lock, loopback bind, kubectl v1.35.0 with Kustomize v5.7.1, kind v0.31.0, Helm v4.1.4 and Docker. Use trusted native executables on PATH. It inspects only the chosen local Docker context and reports blockers without exporting its socket. A matching ready owner supports preview. Creation preflight requires vacant state.

For the next provider step, require exit 0, the selected cluster, Docker context, port and node image, an empty `blockers` object and `execution` equal to `not-performed`. Check `observed.releaseInputs` for `digests-verified` when staging is required. Review `unknowns` independently. Exit 1 means refusal and 2 means invalid arguments. Evidence describes one observation. The future writer must recheck under its own lock and authority. [#439](https://github.com/stanimirivanov/k8s-infrastructure/issues/439) retains the interrupted lifecycle cases from [#483](https://github.com/stanimirivanov/k8s-infrastructure/issues/483).

## Installed replay

The build uses deployment-primitives `10c86200e4caa3615b39563f412339d7c0f9a387` with both hashes in go.sum. Stage module dependencies with `go mod tidy -diff` before going offline. A clean archive without Git metadata can use `GOFLAGS=-buildvcs=false`.

Set `K484_BINARY` to the absolute installed executable. For full recovery coverage set `K484_STORE` to a new absolute directory in a private temporary area. Run `go run ./cmd/k8s-infrastructure/testdata/stage` once with public network access, then run the offline gates above with both variables set. Alternatively point the test at an existing verified digest directory. The test substitutes files only in its private copy.

The replay needs at least 8 GiB available memory and a free loopback port 18443. It uses actual host filesystem, memory, locking and bind probes with recorded native responses. It exercises no live cluster. Without the store variable the test covers absent and incomplete staging only. Without the binary variable it builds a temporary executable.

## Check transition

The provider-go job runs on branch pushes and PRs. It stages locked inputs, then runs the installed replay, coverage, provider independence and native renders offline. The separate validate.yml supply-chain job checks dependency selection and compares the PR event base with the candidate metadata bundle. These jobs run on the PR merge tree with read-only permissions. Neither supplies the independent metadata verdict. Only pull_request_target runs that check from the trusted base SHA. Main at 2968633 still invokes the former interpreter even for drafts. Do not open a PR on that base.

To withdraw the offline candidate, retire its private build and test copies while retaining the evidence. No live target or retained state needs restoration.

## Supplemental K1 checks

Run in a full clean Git checkout containing main revision `2968633115e6c3f3a1005be8c7ba7a757f9a9064`. Set `K484_TOOLS` to an absolute directory containing Helm 4.1.4, kubectl 1.35.0 and three SHA-256-named inputs (Argo CD install manifest, OpenTofu 1.13.10 and kind provider 0.0.4 Linux amd64 ZIPs). The public staging command above can populate a new directory when this variable is set. Keep it separate from the store. Set `GONOPROXY=none` during offline checks.

```text
go test -count=1 -v ./cmd/k8s-infrastructure/testdata/verify
```

The check compares committed paths and modes against the frozen base, including deletions. It also checks all three workflow files, their registration, the module files and selected dependencies. Reassess the allowed delta and review any changed digest before updating the baseline. Restore the reviewed files if a change was unintended.

The render check uses synthetic metrics TLS values, a documentation IP for Cilium and the local database base overlay. It compares all rendered bytes, including RBAC and image pins. The independent build omits the harness, other commands and legacy sources. It combines Go count profiles from unit tests and the separately instrumented installed replay. Each provider package must reach 90% statements and 90% branch exits where present. Exits cover both outcomes of if statements, switch clauses, loop entry and continuation after the loop. Recheck counter positions when changing Go versions. The ordinary installed test still uses the uninstrumented binary.

The baseline Argo CD check substitutes only the locked install manifest and compares resources, ownership, selectors, pod labels, Redis and the complete render. The OpenTofu check copies the reviewed plan fixtures from the four kind roots after comparing them with the frozen base. It uses a private filesystem mirror, disabled backend, readonly lock and absent daemon and kubeconfig paths. Local provider plugin sockets must work. A missing or changed archive blocks validation. Restore the exact input and rerun in a fresh private directory.

## Before the first PR event

Run the following from the clean candidate after verifying the full remote main commit and fetching its history. Use the actual 40-character commit as the variable value. An omitted variable skips the comparison in ordinary branch runs.

```text
K484_METADATA_BASE=<verified-main-sha> go test -count=1 -v ./cmd/k8s-infrastructure/testdata/verify -run 'TestMetadataBundle|TestSelectedMetadataBase'
```

The replay builds the metadata command from the candidate module files and metadata source in a private directory. It runs that binary outside the source tree against a completed template, split reference, comment, code and restored template. Expect exits 0, 1, 1, 1 and 0. The comparison reads Git objects without executing the selected revision. Main at `2968633` fails. A matching candidate used as a control proves only comparison behavior.

The Infrastructure owner must arrange the trusted change through normal protections. Verify the trusted workflow, reviewed module files and metadata package together, including the registered steps. Require read-only permissions, checkout of the event base SHA without persisted credentials, no head code or cache and the unchanged required check name and events. Reproduce the completed template, split paragraph, comment, code and restoration cases from the actual trusted revision. Recheck all triggered jobs before opening even a draft. If any evidence differs, keep the hold and withdraw the candidate.

This verifies the offline Go provider only. It does not qualify legacy consumers, live Argo output, release transformations, advisory freshness or a deployment. Keep manual and path-specific workflows separate. Recheck their triggers against the full PR diff and main push before delivery.
