# Go provider candidate

The Go provider CLI is being developed under [K1](https://github.com/stanimirivanov/k8s-infrastructure/issues/484) for Linux amd64. The first independently runnable routes are no-argument discovery and historical rehearsal preview. They print local descriptions and require no checkout, native tools, or cluster access.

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

The disposable operations require the reviewed shared Go custody, input-set, strict JSON and process contracts. The independent policy tests are available while that dependency is being prepared. Do not select this candidate for an operational cutover until the installed routes, exact immutable shared dependency, and all required checks have been independently verified.

## Check transition

The existing hosted validation still invokes the former interpreter harness. Preserve its guarantees while replacing its implementation. In particular retain the doctor prerequisite versions, script inventory, architectural isolation, dependency and supply-chain checks, policy, native rendering, offline provider tests, coverage requirements, registered plan fixtures, and independent installed replay. Coordinate the equivalent Go gate transition before submitting the candidate for pull request validation. Existing live qualification evidence and held approvals remain separately scoped.

Before activation, withdrawal consists of deleting the candidate distribution from its private staging area and retaining the reviewed evidence. No live target or retained state needs restoration after an offline preview. Recovery from a subsequent live operation must be proved under its own issue and authorization.
