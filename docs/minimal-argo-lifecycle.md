# Minimal-demo Argo lifecycle

- Status: [Implemented](../README.md#status). Require live cycle evidence for the selected disposable target.

## TL;DR

- Install the nine reviewed controller workloads with zero replicas. Resume
  explicitly during the deployment-owned maintenance phase.
- Suspend only after release Workflows are terminal. The provider closes new
  Workflow admission and waits for the actual owned Pods to terminate.
- Resume one controller at a time within the worker envelope. Keep the private
  receipt and use its phase to recover an interrupted operation.
- Use `cycle` to measure an approved disposable suspend and resume, then run
  teardown under a separate approval.

## Ownership and prerequisites

This gate implements [M10-PR20](https://github.com/stanimirivanov/k8s-infrastructure/issues/65).
Deployment owns application quiescence, artifact compatibility, and the order
of maintenance phases. The provider operation observes Kubernetes controller
and Workflow state. Producer progress, database drain, and compatibility remain
separate evidence. [Approved runtime contract](https://github.com/stanimirivanov/fleetiq-deploy/issues/91#issuecomment-7070957050)

Use the same reviewed source, exact target, Docker context, HTTPS port and
private state root established at [cold bootstrap](minimal-bootstrap.md).
Complete the provider [network](minimal-network.md), [database controller](minimal-database.md),
and [namespace delegation](minimal-delegation.md) prerequisites. Prepare the
workload and `<consumer>-releases` namespaces with the exact consumer label and
`app.kubernetes.io/managed-by` set to the consumer. Use the bounded public
delegation document described in the [delegated Argo guide](delegated-argo.md).
Protect the delegation file and keep credentials in the reviewed Secret paths.

The provider owns `<consumer>-gitops-system` and `<consumer>-workflow-system`.
Minimal-demo preserves the explicit workload authority boundary established by
the namespace delegation. The release identities and Workflow controls in the
managed namespace use the approved template allowlist. Review source and
consumer workload authority in the deployment-owned release workflow.

Verify the public Argo manifests with `make delegated-argo-asset-check`.
Use the offline preview's `requiredWorkerImages` field with the
[reviewed Argo staging procedure](minimal-preparation.md#stage-reviewed-images)
to stage the listed immutable controller images on the original worker
before any resume.

The reviewed controller allocation per component is 50m/500m CPU and
64Mi/384Mi memory (request/limit). Each reviewed one-shot initializer has a
full 384Mi memory request and limit. The provider starts the nine controllers
serially and evaluates effective Pod requests and limits alongside all
observed active worker Pods, including init and overhead. Admission by
arithmetic governs whether to start another Pod. Measured fit is a separate
qualification. [Approved resource ledger](https://github.com/stanimirivanov/fleetiq-deploy/issues/92#issuecomment-7071204249)

## Preview and execute

Preview offline with the reviewed public delegation file:

```sh
uv run --locked --offline python -m scripts.minimal_argo install \
  --consumer qual-argo-01 --docker-context default --state-root /private/state \
  --https-port 18443 --delegation /private/argo-delegation.json
```

For a separately approved exact target, append
`--confirm-target qual-argo-01-local --execute`. Use the same selection for
every operation. Choose a shared deadline with `--timeout-seconds` from 10 to
900 seconds. The default is 300 seconds.

| Action | Observed outcome |
|:--|:--|
| `install` | Establish owned provider assets at zero replicas and observe the closed Workflow admission fence. |
| `status` | Compare live owned workload and Pod identities with the private lifecycle receipt. |
| `suspend` | Close new Workflow admission and freeze GitOps intent changes while observing each owned Pod disappear. Require terminal Workflows throughout. |
| `resume` | Verify governing support, close new Workflow admission, and observe a native freeze on GitOps intent changes. Check compatible desired state and worker headroom, then restore and observe the recorded replicas before reopening admission. |

Use `Succeeded`, `Failed` or `Error` as terminal Workflow phases. A missing
phase, pending approval or ongoing execution prevents suspension. Close new
Workflow admission before scaling down. Termination and readiness come from
owned Pods and controller generations. A desired replica count alone supplies
insufficient evidence. Resume rejects active operations, enabled automated
sync and ApplicationSet state requiring separate review. Keep that state
paused or resolve it through the reviewed deployment workflow before retrying.
One provider-owned ConfigMap controls two native admission policies. The
`restoring` mode keeps Workflow creation closed in the release namespace
and denies top-level Application and ApplicationSet creation, updates and
deletion in the selected GitOps namespace. Server-side dry runs check both
kinds. The fully dormant `closed` mode permits reviewed GitOps corrections
while Workflow creation stays closed. The `open` mode returns both scopes to
their normal admission policies.

The [packaged lifecycle](development/capability-api.md#minimal-demo-argo)
uses the same command and v1 receipts. A package migration changes the
reviewed source digest. Finish an interrupted transition with its original
checkout and lock. Never edit the receipt to accept a new digest.

## Recovery

Keep `<target>.argo-lifecycle.json` in the target's private `.local` directory.
Its phase and exact controller UIDs bind the same source, assets and target to
the interrupted operation. Keep prior receipts with the reviewed infrastructure
revision that produced them and use that revision to resume after a rollback.
If a deadline or interruption occurs, inspect
`status` using the original selection and compare the receipt with the
currently observed Pods. Resume checks the live governing ConfigMaps, RBAC,
admission policies and bindings, and namespace ownership against the recorded
UIDs and approved configuration. Install and every resume refuse a legacy
`delegated-argocd` Role or RoleBinding in the selected workload namespaces.
Resolve those grants through their owning workflow. Repeat the pending
operation with exact confirmation after resolving the reported prerequisite.
If GitOps state requires correction after a partial resume, explicitly
suspend again while Workflows are terminal, wait for the observed
`suspended` phase, then make the reviewed correction and retry. Recovery from
`restoring-admission` reestablishes the freeze and checks the recorded
Application identities and specs, terminal Workflows, current worker headroom
and restored Pods before releasing the fence. An identity change requires
explicit review. Keep provider secrets, release state, shared APIs and
consumer resources in place while recovering.

## Disposable lifecycle and peak qualification

Use a separately approved `qual-` target from [host preparation](minimal-preparation.md)
with a successful cold bootstrap and the provider capability gates. Keep the
private selection, original admission request, cold receipt and owner journals.
Use the [FleetIQ namespace and delegation selection](https://github.com/stanimirivanov/fleetiq-deploy/issues/194)
when following its demo book. Store that public delegation as a mode-`0600`
JSON file. Require a successful [Argo staging receipt](minimal-preparation.md#stage-reviewed-images),
a dormant install, and a separately approved initial resume of all nine
controllers on the original worker. Keep the cluster, release Workflows and
Application intent quiescent throughout the measured cycle.

From the coordination checkout, preview with the original attempt and exact
selection. This reads local evidence and gives the lower bound for the window.
Run the bootstrap, installation and initial resume from the reviewed provider
checkout recorded at preparation. The coordinator uses a private copy of that
exact Git revision and the matching locked Python dependencies for the native
collector, lifecycle and qualifier. For the [FleetIQ book](fleetiq-demo-target-contract.md),
that revision remains `db9f01b7db30a4a72581781af35c04f38f9a1ec7`.

```sh
uv run --locked --offline --no-sync python -B -m scripts.minimal_argo cycle \
  --consumer qual-argo-01 --docker-context default --state-root "$attempt" \
  --https-port 18443 --delegation "$delegation" --staging-receipt "$argo_staging"
```

The 600-second default allows two 120-second actions, three 30-second status
reads, two 30-second approvals, and opening and closing sample margins at the
10-second interval. Adjust `--duration-seconds`, `--interval-seconds`,
`--timeout-seconds` and `--approval-seconds` together. The collector's normal
cadence limits still apply. Preflight, collector setup and finalization,
qualification, and process cleanup have separate bounds. Before creating the
cycle lock or saving any cycle evidence, the coordinator checks the original
physical preparation account and free-space floor for the peak receipt,
private source, journals and filesystem allocation overhead. The private
source is limited to 16 MiB and 1,024 tracked files and directories. Its
local Git index points to the pinned tree in the original object store. Each
cycle journal is capped at 8 MiB, with space allowed for atomic replacement.
The coordinator removes its temporary provider copy when it exits normally
and retains the receipts.

After approval for the exact target and plan, repeat the invocation inside the
admitted tooling cgroup with `--cycle-digest "$reviewed_cycle_digest"`,
`--confirm-target qual-argo-01-local` and `--execute`. Keep standard input
available for the two prompts. Enter `suspend <approvalDigest>` at the first
prompt after reviewing the target, original lifecycle and completed opening
sample. The second prompt appears only after observed suspension. Review the
new lifecycle receipt and enter `resume <approvalDigest>` once its separate
approval is granted. Press Ctrl-C or end input to cancel. Native lifecycle
checks confirm Workflow and Application quiescence and the approved receipt
under the target lock before each mutation. The coordinator checks the window
again after saving the approved action checkpoint. A missing approval, stale
identity or inadequate remaining window leaves the operation at its last
observed phase.

The coordinator waits for the full native sampling cadence, including samples
started after observed resume, and calls the existing `qualify` action. It
writes a private `<target>.argo-cycle.<cycleId>.json` with the original
lifecycle receipt, phase checkpoints and the linked peak JSONL and native
qualification receipt. The outcome is `qualified` only when the exact native
qualifier succeeds and its peak digest matches the complete JSONL observed by
the coordinator. Use `scripts.minimal_argo qualify` from the reviewed
provider checkout to recheck a completed receipt with the same original
request and host boot digest.

Qualification checks the complete requested sampling cadence and recomputes
native summaries from the raw measurements. It requires witnessed controller
termination and restoration, installed initializer completion with admitted
resource bounds, native worker and control-plane lifetime memory peaks and
interval CPU counters, measured tooling charge, sampled host and store
pressure within the reviewed floors, and native evidence for each restored
steady container. The raw collector can report unrelated attribution gaps or
missing native records for the intentionally terminated old Pods.

A short initializer can finish and lose its runtime cgroup between scans.
The scoped `qualified` lifecycle result retains the installed init completion
and exact bounds, and reports missing per-init native peaks and the actual
sampled overlap status separately. Unavailable or partial initializer peak
coverage supplies no numerical per-init peak evidence. Missing installed init
completion, incomplete relevant native evidence, breached pressure floors or
stale target evidence blocks the scoped result. All receipts carry
`installedAcceptance: false`. Keep the private qualification receipt with
the lifecycle and peak receipts.


## Interrupted cycles and teardown evidence

Keep the cycle JSON, peak prefix and native receipts on refusal, cancellation,
timeout or interrupted lifecycle. Compare `step`, `pendingAction`,
`originalLifecycle` and `latestLifecycle` against the native `status` read
from the original provider checkout. An `incomplete` peak window can contain
valid samples and still lack the required cadence or final identity checks.
If `requiresLifecycleInspection` is true, use the [recovery procedure](#recovery)
and exact-target approval for any further lifecycle action. Review a new
cycle while the original installation is again observed running.

Record the live qualification and owned retirement on one approved target.
Before the separate teardown approval, privately inspect the immutable
control-plane and worker container IDs from the original journals, their
owned Docker volumes, plus the IDs of reviewed unrelated containers, images,
volumes or shared networks on the same daemon. Use explicit Docker context and
bounded reads. Retain the successful cold-bootstrap receipt separately before
its live path is updated to the teardown tombstone. From the original provider
checkout, after exact deletion approval, run:

```sh
uv run --locked --offline --no-sync python -B -m scripts.minimal_bootstrap down \
  --consumer qual-argo-01 --docker-context default --state-root "$attempt" \
  --https-port 18443 --confirm-delete qual-argo-01-local --execute
```

Keep the `phase: removed` receipt and owner tombstone. Recheck that the exact
journaled nodes and their owned disposable volumes are gone, that the target
label selects no containers, and that the reviewed unrelated identities are
unchanged. Keep the observations private beside the cycle receipt. Live
acceptance, including these teardown checks, remains pending for the
[approved FleetIQ clean-target run](https://github.com/stanimirivanov/fleetiq-deploy/issues/195).
