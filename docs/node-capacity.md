# Capped kind scheduling capacity

- Status: [Implemented](../README.md#status). Full-installation capacity remains unqualified.

## TL;DR

- Docker quotas constrain execution; they do not make kubelet's machine capacity
  container-aware. The scheduler uses **Allocatable**, not the raw capacity field.
- Isolated handoff requires the exact envelope. Kubernetes can schedule
  foundation Pods before the provider reaches that gate.
  Existing targets require a separately approved explicit repair; health never repairs.
- Check [reviewed profile budgets](#reviewed-profile-budgets) before selecting a target.
  The full design remains unqualified. Fresh selection does not authorize resizing.
- This change does not mutate Perfeng, existing profile identities or retained data.

## Root cause and policy

The Stage A observations showed 4 CPUs/16155204Ki allocatable on **each** node,
while Docker enforced 2 CPUs/4Gi per node. The former health sensor checked only
non-empty strings. That could admit workloads against the shared VM's resources.

Use the supported kubelet [Node Allocatable mechanism](https://kubernetes.io/docs/tasks/administer-cluster/reserve-compute-resources/).
For each positively identified node:

1. Read raw `status.capacity` and verify it is at least the enforced Docker budget.
2. Set `systemReserved` CPU/memory to the inaccessible machine-to-container gap.
   This is a kind-specific accounting exclusion, not memory reserved in another cgroup.
3. Reserve 250m CPU/512Mi for real non-Pod kubelet/runtime/OS overhead with
   `kubeReserved`. Reserve another 100Mi through explicit memory eviction.
4. Enforce allocatable on `pods`; do not attempt to enforce the synthetic
   system reservation on a system cgroup. Keep existing disk eviction thresholds.
5. Require the exact expected allocatable values in health/handoff.

The public [kind v0.31.0 template](https://github.com/kubernetes-sigs/kind/blob/v0.31.0/pkg/cluster/internal/kubeadm/config.go)
sets disk eviction thresholds to zero and omits memory from that nonempty map.
The repair preserves those disk settings and explicitly adds `memory.available:
100Mi`; it does not assume the default map was merged. Public source verification
does not assert that a retained node's private config is unchanged; apply still
needs specific authorization for its bounded private-config inspection/write.

System Pods (API server, etcd, DNS, CNI and controllers) share the scheduler
envelope with consumer Pods.
The kubelet still reports host-derived raw capacity. The handoff labels that
field `rawMachineCapacity` and reports `schedulerEnvelope` separately. It never
patches Node status or asserts that raw capacity represents a dedicated machine.

The [quantity comparison](development/dependency-policy.md#kubernetes-quantity-decision)
explains the accepted resource units. The [offline accounting tests](../tests/test_resource_quantities.py)
recompute every role in the six isolated profiles, including the minimal
demo. They reject observations off by one millicore or byte.

## Creation-time reservation experiment

**No-go for rollout ([#259](https://github.com/stanimirivanov/k8s-infrastructure/issues/259)).**
Keep the existing [observed-capacity decision](decisions/0008-capped-kind-node-allocatable.md#creation-time-alternative-259).
No profile selects these inputs. The pinned APIs support per-node routing,
but the asymmetric candidate failed its positive scheduler control.

### Two distinct patch stages

1. [kind v0.31.0](https://github.com/kubernetes-sigs/kind/blob/v0.31.0/pkg/cluster/internal/create/actions/config/config.go#L224-L240)
   applies node patches after cluster patches. Its [v1beta3 template](https://github.com/kubernetes-sigs/kind/blob/v0.31.0/pkg/cluster/internal/kubeadm/config.go#L373-L446)
   contains both bootstrap documents. The [test fragments](../tests/fixtures/kubeadm/nodes.yaml)
   select `InitConfiguration` on the control plane and `JoinConfiguration`
   on the worker. Each points `patches.directory` at its own read-only mount.
   Resolve the relative host paths against the selected fixture profile.
2. Kubernetes v1.35.0 [init](https://github.com/kubernetes/kubernetes/blob/v1.35.0/cmd/kubeadm/app/cmd/phases/init/kubelet.go#L91)
   and [join](https://github.com/kubernetes/kubernetes/blob/v1.35.0/cmd/kubeadm/app/cmd/phases/join/kubelet.go#L210)
   pass that directory to the [local kubelet config writer](https://github.com/kubernetes/kubernetes/blob/v1.35.0/cmd/kubeadm/app/phases/kubelet/config.go#L47-L77).
   Git stores each test patch as `kubeletconfiguration-merge.yaml` because
   the Perfeng archive reader refuses `+`. The test stages the same bytes as
   `kubeletconfiguration+merge.yaml` in scratch space for the local merge.
   The existing minimal-demo HTTPS foundation already owns
   the init patch directory. Its Docker protocol rejects additional mounts.
   Do not replace its directory or relax first-start caps for this experiment.

### Offline results

Run `uv run --locked --offline --no-sync python -m pytest -q --disable-socket tests/test_kubeadm_reservations.py`.
The [fixture](../tests/test_kubeadm_reservations.py) checks the pinned node
image digest and routing, then uses kubectl v1.35.0 local JSON merge on
the relevant kubelet fields. It compares with the current policy and models
allocatable for a synthetic 4 CPU / 16 GiB machine. It never starts kubeadm.

| Profile and role | Assumed Docker cap | Machine gap | Modeled Pod envelope |
| --- | --- | --- | --- |
| isolated-argo-local, both roles | 2 CPU / 4 GiB | 2 CPU / 12 GiB | 1750m / 3484Mi |
| isolated-local, control plane | 1 CPU / 2 GiB | 3 CPU / 14 GiB | 750m / 1436Mi |
| isolated-local, worker | 2 CPU / 4 GiB | 2 CPU / 12 GiB | 1750m / 3484Mi |

Each merge preserves all three zero disk thresholds and reserves 250m /
512Mi for daemons plus 100Mi for memory eviction. Reusing the worker patch
overstates the smaller control plane by 1000m / 2048Mi. If the worker later
reports 5 CPUs or 16383Mi instead, the stale patch yields 2750m or 3483Mi
respectively. Both fail the exact handoff gate. Recomputing from the later
sample restores the modeled envelope.

### Asymmetric baseline refusal

At revision `229bd8a27d1f`, the disposable `isolated-local` baseline
`qual-259-asym-baseline-local` stopped before provider handoff. This was
the current path with read-only observations before reconciliation.
The candidate patches were absent. kind v0.31.0 used the pinned v1.35.0
node image on Linux amd64. Docker reported 20 CPUs and 32,803,147,776
bytes before creation, with 14.89 GiB available on the host.

| Observation | Control plane | Worker |
| --- | --- | --- |
| First Node capacity and allocatable | 20 CPU / 32034324Ki | 20 CPU / 32034324Ki |
| Docker CPU, memory, memory plus swap, PIDs after creation | 1 / 2 GiB / 2 GiB / 2048 | 2 / 4 GiB / 4 GiB / 2048 |
| Required allocatable | 750m / 1436Mi | 1750m / 3484Mi |

Both first Node additions matched the pre-init machine sample. A replay
of the Node and Pod watches from resource version 1 showed why matching
raw capacity alone is insufficient. Both Nodes still advertised the same
machine-wide allocatable at Ready. Both kubelet files had the three zero
disk thresholds and omitted CPU and memory reservations and the memory
eviction threshold. Docker inspection after creation cannot prove
first-start enforcement.

The four static control-plane Pods requested 650m in total. With 100m for
kindnet, requests reached the 750m CPU budget. Both 100m CoreDNS
replicas bound to the control plane before the worker became Ready,
bringing requests to **950m**, 200m above the corrected envelope.
[Workload preflight](../src/k8s_infrastructure_provider/capacity/_repair.py)
counts unbound Pods against each possible destination too. It refused
the correction before any configuration write or provider-induced restart.
The run stopped before it could test restart avoidance. The ownership record was
`partial`. Private evidence includes container IDs, Node UIDs and watch
observations. Do not evict DNS, relax preflight or enlarge a profile to
force this comparison through.

### Live comparison and decision

Four disposable Docker targets ran sequentially at the same revision and
versions as the asymmetric baseline. Each used a private state root,
dedicated kubeconfig and the standard isolated lifecycle. For the two
candidates only, the experiment mounted private copies of the fixtures read-only
at the init and join paths above, recalculated reservations from Docker
`info` immediately before creation and verified the result instead of
performing a corrective write. No profile or first-start policy changed.

| Target | Available GiB before create | First allocatable, control plane / worker | Corrective kubelet restarts | Scheduler result |
| --- | ---: | --- | ---: | --- |
| qual-259-asym-baseline-local | 14.89 | machine / machine | 0 (aborted) | Preflight refused |
| qual-259-equal-baseline-local | 16.15 | machine / machine | 2 | Passed after correction |
| qual-259-equal-candidate-local | 15.90 | 1750m 3484Mi / 1750m 3484Mi | 0 | Passed |
| qual-259-asym-candidate-local | 15.72 | 750m 1436Mi / 1750m 3484Mi | 0 | Positive control failed |

- **Machine sample.** All eight first Node capacities matched Docker's
  20 CPU / 32034324Ki sample. Both candidates advertised the exact envelope
  on the initial `ADDED` events while still NotReady and through Ready.
  Each retained the three zero disk thresholds, 250m / 512Mi daemon reserve,
  100Mi memory eviction and Pod enforcement. Post-create Docker limits
  matched the table above for both asymmetric runs. Both `isolated-argo-local`
  runs used the worker limits on each node.
- **Restarts and scheduler.** Each run that reached qualification restarted
  each kubelet once deliberately and passed the subsequent unchanged
  reconciliation on the original Nodes. These restarts are separate from
  the corrective counts above. On both equal runs each node admitted the
  20m / 32Mi control and rejected requests exceeding the envelope by 1m CPU
  or 1Mi memory with the corresponding insufficient-resource reason.
- **Asymmetric candidate.** Both DNS replicas landed on the worker. Static
  Pods and kindnet still requested all 750m on the control plane. Its
  non-preempting 20m control remained Pending with `Insufficient cpu` until
  the 120-second timeout. The remaining probes never ran. Preserve this
  failure. A correctly reported envelope alone cannot qualify this profile.

**No-go for rollout.** Keep the current provider and pins. The equal result
supports further study on this host only. No host reboot, changed machine
size, independent repeat under different load or minimal-demo trial was
performed. Kubelet restart evidence cannot establish reboot behavior.
Before reconsideration, repeat the [scheduler checks](capacity-qualification.md)
on separately approved fresh targets, compare first reports and limits
under different headroom and recheck after a separately approved reboot.
Never reboot a shared host for this proof.

### Fresh-node recovery

[Decision for #260](https://github.com/stanimirivanov/k8s-infrastructure/issues/260).
None of the [six profiles](#reviewed-profile-budgets) uses creation-time
kubelet patches. Keep reconciliation from observed Node capacity on fresh
targets. The equal result does not qualify the network profiles or the
transition fixture. Minimal demo keeps its first-start Docker caps and
dedicated HTTPS foundation patches. Existing pins, in-flight requests and
transition journals stay on their original path.

- **Preflight refuses a shrink.** Stop before handoff. Preserve the private
  journal, kubeconfig and nodes. Compare assigned and pending Pod requests
  with each corrected budget. More free host CPU cannot increase the
  control-plane budget. Do not evict foundation Pods or bypass preflight.
- **A positive probe stays Pending.** Preserve the probe and scheduler
  reason. Check remaining capacity on the selected node. An insufficient
  CPU rejection here fails qualification even if allocatable is exact.
- **Experimental values differ.** Stop and retain evidence. Never silently
  rewrite the candidate, repair a retained target or switch profiles.
  Use the pinned provider on a separately approved fresh target for a new
  attempt. Cleanup requires separate authorization and identity checks.

## Reviewed profile budgets

Read each pair as CPU / memory. Caps and Docker engine minima use whole CPUs
and GiB. Pod columns show the exact scheduler envelope in millicores and Mi
after reserves, shared by system and consumer Pods. The engine minimum applies
to the whole profile. Check free resources separately before concurrent use.

| Profile | Control-plane cap | Control-plane Pods | Worker cap | Worker Pods | Minimum engine |
| --- | ---: | ---: | ---: | ---: | ---: |
| `isolated-local` | 1 / 2 GiB | 750m / 1436Mi | 2 / 4 GiB | 1750m / 3484Mi | 4 / 12 GiB |
| `isolated-argo-local` | 2 / 4 GiB | 1750m / 3484Mi | 2 / 4 GiB | 1750m / 3484Mi | 4 / 12 GiB |
| `isolated-network-local` | 2 / 4 GiB | 1750m / 3484Mi | 2 / 4 GiB | 1750m / 3484Mi | 4 / 12 GiB |
| `isolated-network-full-local` | 4 / 6 GiB | 3750m / 5532Mi | 4 / 14 GiB | 3750m / 13724Mi | 8 / 24 GiB |
| `isolated-network-transition-test-local` | 2 / 5 GiB | 1750m / 4508Mi | 2 / 5 GiB | 1750m / 4508Mi | 4 / 14 GiB |
| `minimal-demo` | 2 / 4 GiB | 1750m / 3484Mi | 2 / 8 GiB | 1750m / 7580Mi | 4 / 14 GiB |

The [approved FleetIQ design](capacity/fleetiq-full-installation.yaml) also
requires these **physical host** checks before full installation. Measure
available RAM and free space on the volume backing Docker at the idle window.

| Profile | Installed RAM | Available RAM | Free backing storage | Idle window |
| --- | ---: | ---: | ---: | --- |
| `isolated-network-full-local` | 32 GiB | 24 GiB | 30 GiB | Required |

For `minimal-demo`, use [physical host admission](host-admission.md) and
[bounded bootstrap](minimal-bootstrap.md). The transition test requires a
[separate disposable plan](retained-profile-transition.md#minimal-disposable-testing).
Neither qualifies a full installation.

To propose a profile, submit a new `clusters/local-kind/<name>/profile.yaml`
with role caps and an engine minimum, a sizing ledger and host assumptions.
Include the reviewed loader allowlist, intended command routes, table row,
offline tests and a disposable qualification plan in the provider PR. Run
`make docs-check` to compare these tables with the profiles, scheduler policy
and host ledger. Preserve existing profile identities. Consumers retain their
workloads, placement, credentials and acceptance decisions.

Budgets, requested resources and node-role placement are separate gates. This
fix does not guarantee that limits cannot contend, that disk requests are physical
quotas, or that a shared-host benchmark is isolated.

## Offline preview and approved execution

Use the same original consumer/profile/context/state/HTTPS arguments as the
owned target. The example uses a neutral target; substitute only reviewed inputs.

```sh
uv run --locked python -m scripts.consumer_capacity apply \
  --profile isolated-network-local --consumer example \
  --docker-context default --state-root ../example-private-state --https-port 18443
```

Without `--execute`, both `apply` and `health` are pure previews: no subprocess,
private-state read, download or mutation. Exact reservations need live capacity;
the preview gives the deterministic Pod envelope and effects, not a fake live plan.

After merge, review an exact target, idle window and kubelet restart scope before
adding `--execute` to `apply`. Quiesce workload scheduling/configuration throughout
the repair window. Repair is limited to a foundation-only target before Argo,
applications or databases. The initial scan and each pre-write scan refuse
Deployments, StatefulSets, DaemonSets, ReplicaSets, ReplicationControllers,
Jobs, CronJobs and active Pods outside `kube-system`, `local-path-storage`,
`cert-manager`, `cnpg-system` and `cilium-secrets`. Standalone controllers
block repair even at zero replicas with no Pods. CNPG database desired state
also blocks repair before Pods exist. If a scan fails, inspect the target
and permissions before retrying.
It checks existing and pending Pod requests against the reduced envelope before
writes, including traditional init maxima and Pod overhead. Advanced Pod-level
resources, resize and restartable init sidecars are refused. This is not an atomic
admission lock or a maintenance mechanism for an active application. Both nodes' owner/context/incarnation/IDs, Docker
caps, Kubernetes UIDs, pressure and kubelet settings are checked. Both configs
are preflighted before the first mutation and rechecked immediately before writes.
If the ownership record or recorded container IDs change, stop and inspect
the original target before authorizing another attempt.
The node-local config is bounded and must be ordinary; unrelated settings survive.
Unknown reservations, CPU/memory managers or eviction policy are refused.

Each changed node retains `/var/lib/kubelet/config.before-allocatable.yaml` and
receives an atomic, hash-guarded replacement of `/var/lib/kubelet/config.yaml`,
then a bounded kubelet restart. These files remain private inside the original
node; never export their contents. Failure retains config/backup and stops before
advancing. There is no automatic rollback, node deletion, profile migration or
Docker resize. A stale backup/temp file or changed original requires inspection.
Do not remove a backup or edit the ownership record to force a retry.

An already-correct healthy node is skipped. An already-written configuration
whose restart did not complete can be restarted through the same explicit path.
`health --execute` only observes. New creation runs the same configuration step
between Docker limits and CNI/readiness. No step changes legacy Perfeng provisioning.

## Approved complete FleetIQ resource design

Basis: provider revision `41c558a` rendered 19 provider Pods, with main-container
limits of 1664Mi on the control plane and 5632Mi on the worker. The published
FleetIQ charts at `7c516856` add backend 256Mi, static edge 128Mi and PostgreSQL
1024Mi. These are pinned-source planning inputs, not a workload performance test.

| Item | Control plane | Worker |
|:--|--:|--:|
| Provider main-container memory limits | 1664Mi | 5632Mi |
| Consumer steady main-container limits | 0 | 1408Mi |
| System Pod allowance | 2048Mi | Included in provider/application rows; inspect actual placement |
| Release Jobs | 0 | 1024Mi: two bounded 512Mi Jobs |
| App/provider/database rollout overlap | 512Mi | 1920Mi: 384 + 512 + 1024 |
| Init contingency (not a proven bound) | 768Mi | 1536Mi |
| Total planning memory | 4992Mi | 11520Mi |
| Remaining allocatable above that plan | 540Mi | 2204Mi |

Steady main-container requests are much smaller: provider 300m/512Mi on the
control plane and 800m/1280Mi on the worker; application/database requests add
400m/384Mi on the worker. Planned request peaks are 2800m and 2900m respectively,
including system/init/surge allowances. CPU limits intentionally oversubscribe:
worker steady main limits already total 10.5 CPUs. Throttling and latency must be
measured; fitting memory is not performance qualification.

Four Cilium init definitions lack individual limits. Contingencies are estimates,
not a mathematical upper bound. Bound or measure those peaks, sidecars, Pod
Overhead and actual system Pods before accepting the profile. Default backend/edge
placement is not guaranteed by this document; re-render consumer placement and
quotas against the approved nodes. Backups, new device workers, replicas or added
controllers require a new ledger.

Use the [full profile row and physical host checks](#reviewed-profile-budgets)
for admission. Existing project demand counts against
that headroom. These are admission prerequisites, not resource reservations or
permission to alter Docker Desktop. The observed 4-CPU/15.4Gi engine does not meet
them. Stop rather than borrowing another project's capacity.

## Retained-target transition and qualification

1. Merge the provider correction and bind the selected immutable source.
2. Review the [disposable capacity qualification](capacity-qualification.md).
   Authorize its exact target to prove corrected scheduler rejection, kubelet
   restart/idempotence and original node/cluster identity. Legacy retained-target
   repair and injected partial-failure recovery remain separate acceptance work.
3. Separately approve correcting the retained target's **current** envelope.
   Keep its original profile, node caps, node IDs and retained storage.
4. The larger resource design is approved; follow the
   [full-installation transition plan](migrations/fleetiq-full-installation-transition.md).
   The versioned full profile now supports fresh targets. Host eligibility, live
   qualification and explicit retained-target migration remain prerequisites;
   changing `--profile` on existing state must continue to refuse.
5. Re-render full Argo/app/database/release placement, resource quotas and memory
   overlap against the selected profile. Qualify pressure, throttling and API/leader
   stability under cold start, release overlap and restart before Stage B approval.

Design approval does not perform an existing-target repair or enlarged-profile run.
The former permissive health result now fails closed until explicit repair.
Old provider source remains usable for inspection; it is not capacity acceptance.
