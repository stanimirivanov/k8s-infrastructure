# Isolated local consumer clusters

- Status: [Implemented](../README.md#status). Qualify each selected profile separately.
- Base profile: `local-kind/isolated-local`. The walkthrough selects `isolated-network-local`.

## TL;DR

- Start with the [disposable walkthrough](#first-disposable-installation).
  Keep existing consumers on their original profiles. The ID `perfeng` is reserved.
- Supply consumer ID, local Docker context and a private state root explicitly.
- Preview is offline. Every live action requires `--execute`; removal additionally
  requires the exact target name and permanently destroys cluster-local data.
- Base readiness does not qualify NetworkPolicy, ingress/TLS, controllers,
  persistent storage, recovery or physical-host performance isolation.
- Run `make verify` and `make validate`; authorize a concrete disposable target
  separately before claiming live qualification.

## First disposable installation

Use this walkthrough to create a **new** `sandbox-local` on Linux AMD64.
It installs networking and database controllers. It creates no application
database. For an existing target, go straight to
[reuse or recovery](#reuse-or-recovery) with the original inputs.

### Prepare once

Clone the [repository](https://github.com/stanimirivanov/k8s-infrastructure)
and open Bash at its root. Follow [Linux setup](../README.md#local-setup-on-linux-amd64)
through `make doctor` and `make bootstrap`. The first tool downloads and
locked sync need network access or a populated cache. After that, previews
below use the checkout environment offline. Doctor checks engineering tools.
For execution also install Docker Engine with a local socket context and
kind v0.31.0. If kind is missing, use the checksum-verified
`python3 -m harness hosted-stage kind "$PWD/.local/renderers"` in the
private directory on PATH from setup. Create that directory with mode
0700 and add it to PATH if you skipped the renderer downloads.
Check `kind version`.

Review the [network profile budget](node-capacity.md#reviewed-profile-budgets),
free disk and concurrent demand before scheduling an idle window. Bootstrap
can temporarily exceed the node caps. Without staging, installation and health
fetch pinned charts and manifests. Offline Python flags do not disable
those downloads or container image pulls.

### Check a new laptop target

With the [installed command and selection](../README.md#preview-a-disposable-selection),
run `k8s-infrastructure disposable preflight "$HOME/sandbox-kind-state/selection.toml" "$PWD"`
from the matching checkout. This reads local Docker and host metadata and
briefly binds the port. It never downloads or reserves state. For offline
preview only, skip this check.

Stop on exit 1. Follow the fixes in `blockers` and repeat. Exit 0 still
requires reviewing [capacity and upstream unknowns](#preflight-results)
and obtaining approval. Creation repeats the checks and requires the pinned
node image locally.

### Preview the target

Choose an unused name and free loopback HTTPS port. Replace `default` with
your local context if needed. Create the private directory once outside
Git. Stop if it already exists unless you prepared that exact root for the
[installed preview](../README.md#preview-a-disposable-selection). In that case
skip `mkdir` and check every value against your selection. Keep this Bash
session for the following checkout steps.

```bash
mkdir -m 0700 "$HOME/sandbox-kind-state"
sandbox=(
  --profile isolated-network-local
  --consumer sandbox
  --docker-context default
  --state-root "$HOME/sandbox-kind-state"
  --https-port 18443
)
uv run --locked --offline --no-sync python -m scripts.consumer_kind up "${sandbox[@]}"
uv run --locked --offline --no-sync python -m scripts.database apply "${sandbox[@]}"
```

Expect `execution: not-performed` on both previews. Review the cluster name,
`kind-sandbox-local` context, private kubeconfig path, `mutations` and
`approval` before the detailed configuration, budgets and assets. Creation
includes Cilium and Gateway API installation. Review their
[selected assets](../clusters/local-kind/isolated-network-local/releases.json)
as well. Creation reuses the verified release store when selected; otherwise
it downloads the 24 pinned networking assets over host-side HTTPS. Database
installation and disruptive qualification are separate
actions. Stop on any mismatch. No plan is saved. The
[registered plan](registered-kind-targets.md#save-a-plan-for-review) instead
reads live inputs and saves private evidence.

### Stage release inputs

Optional for `isolated-network-local`. To check upstream availability before
creation, use the [installed command and selection](../README.md#preview-a-disposable-selection)
with the matching checkout. After approving HTTPS downloads and private
local writes, run
`k8s-infrastructure disposable stage "$HOME/sandbox-kind-state/selection.toml" "$PWD" --execute`.
This requires no Docker or cluster access. Stop on failure. Expect
`releaseInputs: verified` and `clusterChanged: false`. Repeat to recheck the
same files offline with zero transfers. Installation and health recheck
digests and applicable publisher evidence and still check live identity
and readiness. Stage the pinned kind node image separately. Controllers
need registry connectivity or images available to the nodes.

Inspect usage with `du -sh "$HOME/sandbox-kind-state/release-inputs"`.
Allow up to 816 MiB of payload per set (24 network files up to 32 MiB each
and three controller manifests up to 16 MiB each), plus filesystem overhead.
The two batches each allow four concurrent transfers and 180 seconds.
Files under `release-inputs/sha256` are named by digest. Missing, unsafe or
corrupt entries block reuse without falling back to downloads.

For eviction or repair, stop all users of the root. Confirm the private
path and ownership, reject symlinks and preserve any failure evidence.
Remove only the verified `release-inputs/sha256` directory and any confirmed
abandoned `.pending-*` directories inside `release-inputs`. Keep the parent
to retain offline enforcement. Leave identity and selection files alone.
Repeat staging before reuse. An interrupted first stage with no published
directory can be retried directly.

### Create and install

After explicit approval for this disposable target, run one command at a
time. Stop on the first failure. Creation installs Cilium before waiting
for Ready nodes. Require healthy nodes, CoreDNS, scheduler envelopes and
[network controllers](networking-and-ingress.md#health-and-partial-recovery).

```bash
uv run --locked --offline --no-sync python -m scripts.consumer_kind up "${sandbox[@]}" --execute
uv run --locked --offline --no-sync python -m scripts.consumer_kind health "${sandbox[@]}" --execute
uv run --locked --offline --no-sync python -m scripts.network health "${sandbox[@]}" --execute
```

After reviewing and authorizing the [database installation](database-and-storage.md#preview-installation-and-health),
check cert-manager, CloudNativePG and plugin readiness. Keep the provider
revision, cluster UID and health results privately. Controller readiness
alone cannot establish backup, restore or application acceptance.

```bash
uv run --locked --offline --no-sync python -m scripts.database apply "${sandbox[@]}" --execute
uv run --locked --offline --no-sync python -m scripts.database health "${sandbox[@]}" --execute
```

### Reuse or recovery

Keep the nodes and all three [identity files](#selection-and-ownership) to
reuse this installation. If you have a selection file, repeat the
[installed preview](../README.md#preview-a-disposable-selection) to check
the local binding first. Restore the same Bash array and repeat only the
health commands with approval for that target. Check the original UID
and node IDs. For a stopped node, preserve state and inspect the original
Docker endpoint before any approved restart. Never recreate under a reused
name. Use `ensure` only if creation of a fully absent target is also approved.

On partial creation keep the journal, kubeconfig and nodes. Follow
[network recovery](networking-and-ingress.md#health-and-partial-recovery)
only with complete node and cluster identity. For a partial controller
installation inspect the failure before repeating the same authorized
database apply. Stop on foreign resources or missing identity. Neither
health nor a new profile repairs retained state.

### Dispose separately

Preview whole-target removal first. Verify the exact name, ownership and
[recovery copies](database-and-storage.md#retention-and-recovery-semantics).

```bash
uv run --locked --offline --no-sync python -m scripts.consumer_kind down "${sandbox[@]}"
```

Only after separate deletion approval, confirm the exact name. This destroys
all cluster-local data, including retained volumes on the nodes. Expect
`outcome: removed`. Preserve the journal on failure.

```bash
uv run --locked --offline --no-sync python -m scripts.consumer_kind down "${sandbox[@]}" --execute --confirm-delete sandbox-local
```

## Preflight results

For `nodeImage`, review the digest and separately authorize staging with
`docker --context default pull IMAGE`. Substitute your selected context
and exact reported image. Never delete a conflicting target to clear a check.

Docker needs 4 CPUs and 12 GiB total. The two node caps require 4 CPUs and
8 GiB combined. Preflight subtracts sampled container use from engine totals
and checks Linux available memory separately. These estimates cannot reserve
capacity or predict bootstrap peaks. Confirm an idle window and free space on
both volumes. This profile has no measured installation disk minimum.

The check validates local declarations and reports `observed.releaseInputs`
as `not-staged` or `digests-verified` on success. Confirm registry access
and any unstaged upstream access separately. Both `up` and the creation branch of
`ensure` check again under the state lock before reservation.

## Selection and ownership

For `scripts.consumer_kind`, `scripts.network` and `scripts.database`, spell each
option in full and give it at most once, even when reusing a Bash array.
Use `--option value` or `--option=value` for values. Supply `--consumer`,
`--profile`, `--docker-context` and `--state-root` once for a selected target,
plus `--https-port` for networking. The optional `--hostname`, `--delegation`,
`--request` and `--host-id` follow the same rule where supported.
For live target actions add one `--execute`. Only `down` and network `remove`
accept `--confirm-delete`. Execution requires the exact `<consumer>-local`
name, including case. On argument refusal, check `-h` or `--help` and preview
the corrected selection before execution.

The provider serves multiple projects. This first neutral profile uses separate
clusters because Perfeng's generator/SUT workers are reserved. A consumer `fleetiq`
gets cluster `fleetiq-local`, context `kind-fleetiq-local` and three files under
the selected state root: `.local/fleetiq-local.kubeconfig`,
`.local/fleetiq-local.kind.yaml` and `.local/fleetiq-local.owner.json`.

The owner record binds profile identity, creation nonce, selected Docker
context/endpoint, exact node IDs and observed cluster incarnation. A matching
name or kubeconfig alone never grants adoption. Ordinary health and handoff
observe only; ensure reuses only a complete healthy identity or creates a fully
absent target. It never repairs a partial or foreign target implicitly.

Use your own mode 0700 state root and keep its managed `.local` directory
at 0700. Each owner record, kind configuration, kubeconfig, transition journal
and lock must be a regular file owned by you with mode 0600 and one link.
Symlinks are refused. If a check fails, stop and inspect ownership, permissions
and link counts privately with `stat`. Verify the original target with Operations
before correcting permissions or retrying. Never recursively change permissions,
replace a linked file or discard a journal to bypass a refusal.
No global kubeconfig or credential store is changed. Do not commit owner
records or kubeconfig bytes, and do not copy another consumer's credentials.

## Profile and resource envelope

The checked-in profile pins kind `v0.31.0`, Kubernetes `v1.35.0` by node-image
digest, Linux/amd64 nodes, loopback API access and dynamic API port selection.
One control plane and one worker carry `k8s-infrastructure.io/consumer` and
`k8s-infrastructure.io/role` labels. No workload namespace, host mount or
application host port is provisioned.

Check [Kubernetes support and replacement](kubernetes-maintenance.md) before changing versions.

Check the Linux Docker engine and both node caps against the
[`isolated-local` row](node-capacity.md#reviewed-profile-budgets).
After kind bootstrap each node also has a 2048 PID limit and no container swap.
These limits are inspected before success. Existing or unrelated containers are
never updated. Initial kind bootstrap precedes these limits and can transiently
use more resources; coordinate an idle host window before execution.

Select `--profile isolated-argo-local` explicitly for the delegated Argo capability.
Use its larger control-plane budget. Native delegated Argo testing found that the smaller base
control plane failed liveness during Argo OpenAPI schema discovery. Both profiles keep the same engine
minimum, node-image pin, PID and swap restrictions. The profile name and budget
digest are part of the ownership record: switching profiles refuses existing
state rather than resizing/adopting it. Recreate only an explicitly authorized
disposable target; an existing consumer needs a separately reviewed migration.

Engine minimums do not prove free host capacity. Separate clusters share the
engine, kernel, storage and host. They do not isolate Perfeng benchmark timing.
The handoff reports raw machine capacity, Docker budgets and a verified safe
scheduler envelope separately. The provider verifies reservations before
handoff. Kubernetes can schedule foundation Pods earlier. See the
[fresh-node decision and recovery steps](node-capacity.md#fresh-node-recovery)
if capacity preflight refuses a new cluster. Health rejects inflated legacy
allocatable values. Retained nodes need
an explicitly approved [capacity repair](node-capacity.md), never implicit ensure
repair. Consumer workload budgets and placement still need their own acceptance.

## Full-installation profile

`isolated-network-full-local` implements the approved larger resource design for
**fresh targets only**, using the same pinned networking/database/Argo assets as
the existing network profile. It requires explicit `--https-port` and keeps the
same loopback-only API/HTTPS bindings, PID limit and no-swap policy.

Creation checks the [full profile engine minimum](node-capacity.md#reviewed-profile-budgets)
before reserving state or creating nodes. Verify the separate physical host
requirements in that guide and the
[transition gates](migrations/fleetiq-full-installation-transition.md). Bootstrap
is temporarily uncapped, as for existing profiles. Live full-stack capacity and
performance qualification are pending; health proves the declared foundation
checks and explicitly reports full-installation acceptance as unqualified.

The new profile is accepted by consumer lifecycle/capacity, network, database and
delegated Argo commands. Capability health and handoff still require their own
installation/observation; selecting the profile installs neither Argo nor a
consumer database or workload. No controller version, authority or workload
resource limit changes follow from the larger node budgets.

Use the following **offline** preview with a prepared private state directory:

```sh
uv run --locked python -m scripts.consumer_kind up \
  --profile isolated-network-full-local --consumer example \
  --docker-context default --state-root ../example-private-state --https-port 18443
```

Existing state with `isolated-network-local` must refuse this selection. Do not
edit its owner record, remove backups or recreate the target. The explicit
retained transition is a [separate explicit capability](retained-profile-transition.md)
with live qualification pending. Any execute,
cleanup, engine resize or qualification needs exact-target authorization.

## Offline preview

For policy-enforcing networking and HTTPS, select the dedicated
[`isolated-network-local` profile](networking-and-ingress.md) with an explicit
`--https-port`. It disables the default CNI/kube-proxy only on a fresh target;
it cannot migrate/adopt an existing profile or retained Perfeng cluster.

Create an operator-private state directory outside Git first, then select it:

```sh
uv run --locked python -m scripts.consumer_kind up \
  --profile isolated-local --consumer fleetiq \
  --docker-context default --state-root ../consumer-state
```

Use the exact local socket context configured on your host; `default` is an
example selection. Preview reads checked-in configuration and validates paths,
but starts no process, reads no kubeconfig/owner record and creates no state.
It returns the kind configuration, resource envelope and requested operation.
Other preview actions are `ensure`, `health`, `handoff` and `down`.

## Explicit execution and handoff

After reviewing the exact target and obtaining execution authorization, repeat
the selected command with `--execute`. SSH/TCP Docker endpoints are rejected;
ambient Docker/Kubernetes redirections cannot override the explicit selection.
External commands inherit the existing bounded private-output adapter.

`health --execute` and `handoff --execute` require the original owner record,
endpoint, node IDs, kubeconfig and cluster incarnation to agree. They verify
node version/placement/readiness/pressure, container limits and CoreDNS rollout.
Creation allows up to 90 seconds for the complete node checks to converge after
Ready: bootstrap taints can disappear later than the Ready condition. The final
checks are unchanged; ordinary health/handoff never mask a failed observation
by waiting for recovery.
They report public identity/capacity, provider Git revision/dirty flag and
explicitly unqualified capabilities. Dirty or unmerged source observations
must not be promoted as a reviewed provider release.
When executing a verified Git archive, no provider `.git` directory exists;
source identity is marked `caller-required` rather than discovering a parent
repository or failing after cluster creation. The consumer must bind its
independently verified immutable selection to that observation.

For a disposable target, authorize `down --execute` with
`--confirm-delete fleetiq-local` only after inspecting its preview. Removal
verifies identity, deletes only its recorded node container IDs and anonymous volumes, proves no named node
containers remain and removes only its three state files. Other consumer state
is retained. This is not the cleanup path for retained application data.

## Failure and recovery

**Stop if a command exceeds its [output budget](development/capability-api.md#shared-kubernetes-and-command-operations).**
Read the tool, stream and byte limit. No partial result is usable. The
command may already have changed the target. Preserve private evidence
and compare the owner, context, node IDs and last confirmed phase before
choosing the authorized action below. Do not retry or repair automatically.
If inspection also exceeds the limit, ask Operations to review the tool
and target privately. Never paste raw output into a ticket.

Cancellation, timeout and overflow stop the owned process group. Cleanup
allows five seconds to reap the leader and discard late output. A process
outside that group may survive and inherited locks last until the last
holder closes them. If cleanup times out or the lock stays busy, stop and
inspect the holder with Operations. Never bypass the lock.

**Stop on a storage error or an unconfirmed owner update.** Preserve
the original private directory, files and permissions. Inspect them
with Operations before using the phase table below. A visible phase
alone cannot confirm that a write completed. Do not retry a mutation,
resume removal, restore old bytes or recreate a target to test it.

Reservation syncs the state root and each new private file and its
directory before cluster creation. Owner updates sync a temporary file,
replace the checked owner and sync the directory before reporting
success. A failure before replacement leaves the prior owner. After
replacement the new bytes may be visible even when the directory sync
failed. These local filesystem checks cannot establish survival after
power loss, live cluster health or recovery readiness.

Inspect the original private owner record before choosing a recovery action.
Keep the same profile, context, state root and listener. Never edit the phase.
If the JSON is malformed or repeats a field, stop even if the values agree.
Preserve all remaining files and their permissions. Inspect the original
private identity and kind configuration with Operations before retrying.
Never rewrite the record, pick a value or recreate the target to clear a refusal.

| Recorded phase | Permitted next step |
| --- | --- |
| Absent | Create only when files and target are absent. A confirmed removal retry can check absence. |
| `creating` | Preserve the reservation. Inspect the original endpoint and any nodes with Operations. |
| `provisioned` or `partial` | With complete matching identity, inspect limits and [resume networking](networking-and-ingress.md#health-and-partial-recovery) on an eligible network profile, or separately confirm removal. Missing identity requires Operations review. |
| `ready` | Use health, handoff or ensure for the same target. Destruction requires separate confirmation. |
| `deleting` | Resume only the same confirmed removal using the original journal. |

Creation, network recovery, removal, explicit capacity repair and retained
transition writes take a nonblocking Linux lock on the existing state root.
This also serializes different targets sharing that root. If busy, inspect
the active operation and wait for it to exit. Then reload the original
evidence. Leave lock files and the state directory intact. Older provider
revisions may not participate, so never run them concurrently on this state.

- Existing cluster or state: stop and select its original owner/state root.
  Creation will neither replace it nor regenerate access credentials.
- Wrong endpoint, node IDs, incarnation or configuration: stop; investigate the
  mismatch without relabeling, resetting the record or copying credentials.
- Failed creation: partial resources and state remain for bounded inspection.
  Health/ensure cannot promote them into a healthy identity. Confirmed removal
  works only when node IDs and incarnation were already positively observed;
  earlier failures require a separately reviewed recovery of the partial target.
- Interrupted deletion: state remains `deleting`. An exact retry verifies the
  endpoint, resumes only recorded immutable IDs that remain, and refuses
  replacement containers. Already absent IDs are not removed again.
  Retry the same confirmed `down` after any interruption during file removal.
  Once the kubeconfig is gone, the retry only removes remaining private files
  after validating the deleting owner and proving both IDs and the named
  cluster absent. It accepts a missing `kind.yaml` only at this stage.
  After the owner is removed, an exact retry checks for leftover files and
  cluster or container replacements without deleting anything.
- Unavailable API: starting removal cannot bypass incarnation verification. An
  already committed `deleting` journal can finish its verified immutable IDs
  without a functioning API; otherwise recover the owned control plane first.
- Resource/pressure failure: stop before consumer installation. Do not raise
  limits, consume reserved Perfeng capacity or replace a retained cluster as a repair.

## Capability progression

[Compare the profiles](profile-chooser.md#isolated-targets) before choosing
a new target. See the [glossary](../GLOSSARY.md) for historical stage names.

The base uses kind's default networking. For policy enforcement and
trusted ingress, qualify a fresh [network profile](networking-and-ingress.md).
Preserve the CNI on retained targets. Qualify [delegated Argo](delegated-argo.md)
and [database storage](database-and-storage.md) independently before consumer
installation and product checks. See [ADR 0004](decisions/0004-isolated-local-consumer-profiles.md).
