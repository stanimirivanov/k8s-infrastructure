# Kubernetes maintenance and replacement

## TL;DR

- **Review due now.** On 2026-12-22 this checkout still selects 1.35.0.
  [Kubernetes 1.35](https://kubernetes.io/releases/1.35/) enters maintenance
  on **2026-12-28** and reaches end of life on **2027-02-28**.
- Start with the table below. No cluster access is needed to choose a route.
  A consumer lock takes precedence over this checkout for that target.
- [Candidate review](evaluations/kubernetes-candidates.md) holds both alternatives. Keep the original launcher.
- [ADR 0017](decisions/0017-kubernetes-maintenance.md) proposes the schedule
  and replacement policy. No candidate, live operation or cutover is approved.

## Choose the next action

| Situation | Decision owner | Next action | Boundary |
| --- | --- | --- | --- |
| New patch on a supported minor | Infrastructure | Review a fresh patch candidate | Verify the kind image and toolchain together. Keep the current selection until qualification and review pass. |
| Minor approaching maintenance | Infrastructure | Qualify a successor minor | Start 90 days before end of life or immediately on a shorter notice. A patch cannot extend the minor's lifetime. |
| Consumer with a pinned provider | Consumer owner | Keep the original selection | Check its own lock, profile and support deadline. Open a separate cutover decision even if the provider has moved on. |
| Minor past end of life | Operations | Stop new installations | Escalate retained use to the owner for isolation, recovery or retirement. Never destroy it by default. |

Apply all relevant rows. For example, a pinned 1.35 target needs a successor
review now, but its operator keeps using the original launcher for authorized
recovery. If the selected revision, endpoint or UID is uncertain, stop and
inspect the original private evidence before attempting any action.

## Review calendar

Infrastructure checks the [patch schedule](https://kubernetes.io/releases/patch-releases/)
monthly and on release or security notices. Record the date, primary links,
affected profiles, owner, decision and next deadline in the tracking issue.
Review routine patches within seven days and urgent advisories immediately.
Recheck before selecting a candidate. Maintenance releases are discretionary
and limited in scope. After end of life, expect no upstream fixes.

| Upstream series | Latest patch checked 2026-12-22 | Maintenance starts | End of life |
| --- | --- | --- | --- |
| [1.35](https://kubernetes.io/releases/1.35/) | 1.35.12 | 2026-12-28 | 2027-02-28 |
| [1.36](https://kubernetes.io/releases/1.36/) | 1.36.8 | 2027-04-28 | 2027-06-28 |
| [1.37](https://kubernetes.io/releases/1.37/) | 1.37.4 | 2027-08-28 | 2027-10-28 |
| [1.38](https://kubernetes.io/releases/1.38/) | 1.38.0 | 2027-12-28 | 2028-02-28 |

Under the proposed schedule the 1.35 review start was **2026-11-30**.
The successor decision is outstanding. Infrastructure should record a
shortlist or blocker in [#446](https://github.com/stanimirivanov/k8s-infrastructure/issues/446)
by **2026-12-28**. Compare the latest feasible 1.35 patch as a bridge with
a supported successor. Prefer the longest remaining support window that
passes all checks. A Kubernetes release alone does not establish that a
compatible kind image exists.

By **2027-01-29** (30 days before end of life), the repository owner should
review qualification evidence or record the failed gate, mitigation, owner
and a retry date within seven days. Consumer owners should schedule cutover
or isolation before **2027-02-28**. Recheck unresolved cases weekly. Never
treat a missed deadline as approval. These are review dates, not CLI timers.

## Current checkout

| Boundary | Version or accepted minors | Companion |
| --- | --- | --- |
| Isolated profiles | v0.31.0 | `kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f` |
| Isolated kubectl | 1.34, 1.35, 1.36 | Stable patch versions only |
| Controller renderer | v1.35.0 | v5.7.1 |

The first row pairs kind with its [published node image](https://github.com/kubernetes-sigs/kind/releases/tag/v0.31.0).
The last row pairs kubectl with embedded Kustomize. Upstream allows
[kubectl within one minor of the API server](https://kubernetes.io/releases/version-skew-policy/#kubectl).
That window is not a list of tested renderers or maintained client releases.
For example, kubectl v1.35.0 is outside the window for 1.37 and 1.38 servers.

### Review together before changing a pin

- **Provisioning.** Check all six [profile selections](../src/k8s_infrastructure_provider/isolated/_profile.py),
  the [Perfeng configuration](../clusters/local-kind/perfeng-local/cluster-config.yaml)
  and [literal lock inputs](../scripts/local_kind.py). The OpenTofu roots
  [pilot](../clusters/local-kind/iac-pilot/main.tf), [baseline](../clusters/local-kind/kind-baseline/main.tf),
  [checkout](../clusters/local-kind/kind-perfeng-checkout/main.tf) and
  [recovery](../clusters/local-kind/kind-recovery-qualification/main.tf)
  select the same node image with OpenTofu 1.13.10 and kind provider 0.0.4.
  The provider plugin has its own version, independent of the kind CLI.
- **Runtime.** [Isolated readiness](../src/k8s_infrastructure_provider/isolated/_runtime.py),
  [capacity repair](../src/k8s_infrastructure_provider/capacity/_repair.py)
  and [registered qualification](../scripts/providers/local_kind/registered_qualification.py)
  expect kubelet v1.35.0 exactly. Recheck [stopped-node creation](decisions/0016-bounded-kind-prestart.md),
  kubeadm patches, Docker caps, [allocatable budgets](node-capacity.md#reviewed-profile-budgets),
  controller requests and restart persistence. Recalculate spare host capacity
  for both targets before allowing overlap.
- **Tooling.** [Package metadata](../pyproject.toml) permits Python ≥3.12.
  The [development baseline](../README.md#development) checks Python 3.12,
  uv 0.12.5, Helm v4.1.4 and the renderer pair above. Check
  [staged binaries](../harness/hosted_fixtures.py), [cold preparation](../src/k8s_infrastructure_provider/cold_start/_preparation.py)
  and [controller rendering](../src/k8s_infrastructure_provider/assets/_kustomize.py)
  separately. A successful package install does not qualify a Kubernetes version.
- **Addons.** Review [Cilium and Gateway API](../clusters/local-kind/isolated-network-local/releases.json),
  [cert-manager, CNPG, Barman and kind storage](../clusters/local-kind/isolated-network-local/database/releases.json),
  [Argo CD](local-argocd.md), [Workflows](local-argo-workflows.md) and
  [metrics](../src/k8s_infrastructure_provider/resource_metrics/_chart.py).
  Update Helm's simulated Kubernetes version for metrics and [network rendering](../src/k8s_infrastructure_provider/network/_assets.py).
  Recheck upstream support, removed APIs, CRDs, admission, image digests,
  [publisher evidence](development/dependency-policy.md#addon-publisher-verification)
  and storage behavior for each selected profile.
- **Archives.** Compare old and candidate source, wheel and consumer previews
  separately. [Perfeng replay](development/provider-consumer-pin-qualification.md)
  checks the historical reader and archive. Use the consumer's actual lock
  and acceptance suite before a separate repin. Preserve the prior archive.

## Replace a retained target

1. **Identify and protect the source.** Operations records its owner, revision,
   profile digest, context, daemon, node IDs, cluster UID and storage inventory
   privately. Resolve pending recovery first. The consumer verifies a restorable
   application backup outside the nodes. If capacity or restore proof is
   missing, stop. A [profile transition](retained-profile-transition.md)
   enlarges resources and cannot upgrade Kubernetes.
2. **Prove the candidate.** Run offline verification and archive comparisons.
   With separate named disposable approval and headroom, verify exact versions,
   readiness, DNS, PVC write/read, selected controllers, capacity and restart
   recovery. Keep evidence per profile and revision. A failed gate blocks
   promotion. Preserve the attempt for inspection.
3. **Create separately.** After approval, Operations uses a distinct name,
   registration where applicable, private state, context and free ports.
   Verify new node IDs and a new kube-system UID. Issue fresh access and
   rebind consumer references. Never copy owner files, kubeconfigs, plans,
   credentials or cluster identity. Recreate claims and restore data through
   the consumer's tested procedure. Node-local volumes do not move automatically.
4. **Cut over or revert.** The consumer owner approves a separate lock change,
   quiesces writers, completes the final transfer, verifies data and application
   health and switches traffic. Keep only one writer. Before new writes,
   rollback can restore the old lock and routing after checking the original UID.
   After new writes, freeze both sides and reconcile or restore the latest
   data before switching back. Stop if consistency is uncertain.
5. **Retire separately.** Keep the original until the consumer accepts recovery
   and the rollback window closes. Require separate destruction approval via
   [registered](registered-kind-targets.md) or [isolated](isolated-local-consumers.md#failure-and-recovery)
   teardown. Verify absence and retain private evidence.
