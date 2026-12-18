# Local-kind lifecycle

- Status: [Implemented](../README.md#status). Perfeng adopted the pinned lifecycle.
- Profile: `perfeng-local`
- Existing environment entry point: `perfeng-environment` through its immutable selection

## TL;DR

- This guide covers the reserved Perfeng profile. For a new laptop target,
  use the [disposable installation](isolated-local-consumers.md#first-disposable-installation)
  or [registered operations](registered-kind-targets.md#use-just).
- Commands remain offline previews unless `--execute` is supplied.
- Live execution verifies the exact cluster, Docker endpoint, kubeconfig and
  node identity and bounds each external command to 600 seconds.
- `perfeng-environment` records its cutover as accepted and remains the supported
  entry point through its selected provider revision.
- The profile preserves the cluster name, context, Kubernetes image, node
  topology and kubeconfig filename in the consumer lock.
- Do not invoke this release against the existing environment independently of
  the reviewed consumer cutover.

## Current ownership boundary

Use the [recorded Perfeng selection](../README.md#perfeng-selection)
for the cutover date and reviewed provider pin. A provider merge does
not adopt or recreate an existing cluster.

The default state root is this checkout, so it cannot adopt the
existing Perfeng cluster, whose dedicated kubeconfig remains under
`perfeng-environment`. Access to that cluster requires selecting the consumer
state root explicitly, and the provider then verifies the kubeconfig against
the named kind cluster before using it.

The infrastructure lifecycle includes only:

- cluster creation;
- exact cluster and kubeconfig identity checks;
- node and CoreDNS health;
- reuse of a healthy owned cluster; and
- explicitly confirmed destruction.

Perfeng namespace bootstrap was not carried across. Consumer namespaces and
workloads remain environment composition.

## Reviewed profile

The profile is stored at
`clusters/local-kind/perfeng-local/cluster-config.yaml` and is validated against
the compatibility identity in the [pinned launcher](../scripts/local_kind.py).
The [archive adapter](../scripts/providers/local_kind/perfeng.py) binds that
identity to the [packaged lifecycle](../src/k8s_infrastructure_provider/perfeng/__init__.py)
from the selected revision. No separate provider installation is required.

It preserves:

- cluster name `perfeng-local`;
- context `kind-perfeng-local`;
- kubeconfig filename `.local/perfeng-local.kubeconfig` under the selected
  state root;
- kind `v0.31.0`;
- Kubernetes `v1.35.0` using the reviewed immutable node-image digest;
- one control-plane node; and
- dedicated performance-generator and SUT worker labels.

Changing any profile field fails offline validation until the compatibility
identity and its tests are reviewed together.

## Offline preview

Install the locked environment, then preview the lifecycle:

```sh
uv sync --locked
uv run --locked python -m scripts.local_kind up
uv run --locked python -m scripts.local_kind ensure
uv run --locked python -m scripts.local_kind health
uv run --locked python -m scripts.local_kind down
```

Preview the existing Perfeng state boundary explicitly without accessing it:

```bash
uv run --locked python -m scripts.local_kind health \
  --state-root ../perfeng-environment
```

Preview reads the checked-in profile and prints exact command arrays. It does
not invoke Docker, kind or kubectl, create `.local`, read a kubeconfig or contact
a cluster.

The destructive preview shows the exact named cluster and dedicated kubeconfig.
It does not delete either resource.

## Explicit execution

For an existing consumer, operate through its selected launcher. The following
shows the provider call for an independently authorized health check from the
matching revision. Adding `--execute` contacts the selected target.

```bash
uv run --locked python -m scripts.local_kind health --execute \
  --state-root ../perfeng-environment
```

The actions are:

- `up` creates only when neither the named cluster nor its kubeconfig exists;
- `ensure` creates an absent target and runs `health` on both fresh and
  existing targets;
- `health` verifies the cluster, kubeconfig, nodes and CoreDNS without changing
  desired state; and
- `down` additionally requires `--confirm-delete perfeng-local` and permanently
  removes cluster-local data.

Before each `kind get clusters`, execution checks `DOCKER_HOST` and inspects
the selected Docker context. This includes both the initial `ensure` lookup
and the action it selects. If refused, clear any remote `DOCKER_HOST` override
and select a local socket context before retrying. Preview skips both checks.

For `up` and a fresh `ensure`, the provider runs `kubectl version --client`
before creating the state directory, reserving the dedicated kubeconfig or
starting nodes. If the check fails, install kubectl or correct `PATH`, run
the same client command locally and retry. This check needs no cluster
credentials and leaves no reservation to clean up.

A successful `ensure` requires the expected placement labels, Ready and
schedulable nodes without pressure, and a successful CoreDNS rollout.
If health fails after creation, the cluster and dedicated kubeconfig remain
available for diagnosis. Correct the reported problem and retry `ensure`
with the same state root. It rechecks the existing target without recreating
it. Standalone `up` still stops after the readiness wait.

Live commands reject redirected state, remote Docker endpoints, the wrong kind
version, incomplete or foreign identities, unhealthy nodes and timeouts. A
failed creation is retained for inspection and is never automatically deleted.

## Recorded consumer cutover and future promotions

The consumer records its initial cutover as accepted. Preserve that record;
do not repeat it. Future provider selection changes require a separate consumer
issue and pull request preserving these original compatibility gates:

1. `perfeng-environment` consumes this implementation from an immutable merged
   infrastructure revision and changes its operator commands in the same
   review.
2. The selected state root preserves or deliberately migrates the existing
   dedicated kubeconfig without changing cluster identity.
3. Preview, status, health and destroy retain their target-verification and
   bounded-execution behavior.
4. Provider health followed by local platform health, smoke and
   restart-persistence acceptance pass before the old implementation is
   removed.
5. Rollback restores one active owner without replacing the cluster, Argo CD,
   credentials, volumes or retained evidence.

## Troubleshooting

### Profile validation fails

Run the repository tests and compare the YAML with the exact identity in
`load_profile`. Do not relax validation to accept an unreviewed node image,
public API address, topology or label.

### The named cluster exists without the selected kubeconfig

Select the state root containing the dedicated kubeconfig. Do not regenerate or
copy credentials merely to bypass the identity check. Before the consumer
cutover, continue using its supported operator command.

### Preview shows an unexpected path

Run from the repository checkout with the locked Python environment. Do not
copy the profile or use a symlinked state path as a workaround. Path and state
handoff are part of the consumer cutover review.

### Existing cluster needs diagnosis

Use the supported `perfeng-environment` entry point and its immutable provider
selection. Diagnose consumer workloads through their owning environment;
do not execute this checkout's mutable branch against retained state.

### An external command times out

Each Docker, kind or kubectl process is stopped after 600 seconds. Inspect the
named local target and retained state. Do not increase the timeout or recreate
the cluster without diagnosing the blocked dependency.

## Provenance

The implementation was imported through a filtered-history merge from
`perfeng-environment`. See the
[migration record](migrations/local-kind-history-import.md) for the donor
revision, selected paths and commit mapping.
