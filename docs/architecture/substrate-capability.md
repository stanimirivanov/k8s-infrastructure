# Kubernetes substrate capability boundary

- Status: Initial contract
- Applies from: repository foundation

## TL;DR

- Infrastructure provides Kubernetes and selected controllers. Check the
  [profile](../profile-chooser.md) and [evidence](../../README.md#status) for
  each operation. Consumers deliver their own desired state.
- The handoff contains identities and capabilities, never credentials or
  Terraform state.
- Provider implementations may differ, but each must report the same core
  capability categories and fail clearly when a requirement is absent.
- The first local implementation must preserve `perfeng-local`,
  `kind-perfeng-local` and its dedicated kubeconfig path.
- This is a human-readable v0 contract. A versioned machine schema waits until
  at least two implementations demonstrate stable common fields.

## Purpose

The boundary prevents reusable infrastructure and consumer-specific deployment
composition from becoming one system. It tells an environment repository what
it may rely on without exposing provider credentials, state layout or internal
provisioning choices.

The provider implementation is responsible for proving the claims it emits.
The consumer is responsible for deciding whether those claims meet its
requirements before reconciling workloads.

The [shared zot registry proposal](shared-zot-registry.md) describes how
Infrastructure would qualify an external registry for isolated consumers.
The issue tracks service qualification before consumer enrollment.

## Perfeng deployment consumer

[Perfeng Deploy](https://github.com/stanimirivanov/perfeng-deploy) owns target placement requirements, product listener selection and the first workload root for new deployment releases. The provider owns registration, plan and state custody, UID checks, controller bootstrap and evidence of the qualified substrate.

The existing registered checkout profile embeds Perfeng labels. Moving them behind a bounded consumer specification requires a reviewed provider change. Verify equivalent topology, placement and loopback binding on a disposable Perfeng target, exercise a second consumer, and demonstrate that registration and saved-plan safeguards still hold. Switch existing targets only after their owner approves the cutover.

## Infrastructure-owned lifecycle

The infrastructure repository owns:

- creation, identity checks, status and explicit destruction of the Kubernetes
  substrate;
- delivery of a dedicated kubeconfig and exact context outside Git;
- node architecture and Kubernetes-version qualification;
- dynamic storage capability qualification;
- DNS and outbound-connectivity qualification;
- installation, version selection and readiness of Argo CD;
- optional namespace-scoped Argo Workflows installation and controller readiness,
  without consumer release templates or product execution authority;
- optional ingress, load-balancer and external-secret capabilities when a
  provider profile declares them;
- an optional resource Metrics API package with explicit serving-TLS provisioning,
  while consumers retain their Argo CD selection and benchmark eligibility;
- provider IAM required to create and operate the substrate; and
- provider-specific cost preflight, inventory evidence and recovery guidance.

It does not reconcile consumer workloads or create their namespaces,
credentials, databases, object stores, policies or acceptance evidence.

## Consumer-owned lifecycle

A consumer such as `perfeng-environment` owns:

- its Argo CD Projects, root Application and child Applications;
- workload namespaces, charts, overlays and immutable release selections;
- application identities, Secrets and initialization;
- schema/data migrations and runtime configuration;
- compatibility checks beyond the generic substrate capabilities; and
- product health, smoke, persistence and performance acceptance.

A consumer must not mutate infrastructure-owned resources as an implicit repair.
If a capability is missing or stale, it must fail with an actionable diagnosis.

## Local handoff

Trace a synthetic consumer named `example` on `isolated-network-local`.
Start with an existing owner-only state directory outside Git. Keep the
same profile, consumer, Docker context, state root and HTTPS port throughout.
Run the linked previews without `--execute` and check for `example-local`
and `execution: not-performed`. Each live step needs separate approval for
the exact target.

1. **Infrastructure boots the network.** This profile disables kindnet and
   kube-proxy. After recording node identity and applying capacity settings,
   the provider installs the [pinned Cilium CNI and Gateway APIs](../networking-and-ingress.md#preview-and-creation)
   before waiting for Ready nodes. Waiting for an in-cluster GitOps controller
   to supply its own Pod network would block bootstrap. On failure keep the
   partial record and follow [network recovery](../networking-and-ingress.md#health-and-partial-recovery).
2. **The consumer declares the boundary.** Create and label `example-apps`
   and `example-releases` under consumer authority. Adapt the
   [delegation example](../delegated-argo.md#namespace-and-ownership-contract)
   to `example` and `example-apps`. For its preview use the network target
   above, including `--https-port`, instead of switching to the Argo-only profile.
3. **Infrastructure checks the delegation.** Preview delegated Argo
   `apply`, `health` and `handoff` with the same inputs. Expect
   `example-releases` and the same delegation digest each time. Preview
   cannot prove readiness. At execution the provider owns pins, shared
   APIs, controllers, delegated grants and admission rules. Check the target
   UID, provider revision, delegation digest and controller health before
   release. Keep private access material out of this evidence. Stop on an
   ownership mismatch. Only the provider upgrades or repairs these addons.
4. **The consumer selects the release.** Follow [private credential delivery](../delegated-argo.md#local-credential-delivery)
   for any required access. Use a consumer AppProject and Application to reconcile an
   example Deployment in `example-apps` at a reviewed revision. Keep provider
   resources out of the Application and its prune set. The consumer verifies
   rollout and product health and decides whether to roll back.
5. **Recover by owner.** The operator verifies the original target and private
   state before resuming infrastructure work. A replacement needs a new UID
   handoff and fresh access. The consumer restores its data and verifies the
   release against [its recovery records](../database-and-storage.md#retention-and-recovery-semantics).

**Production-optional** choices include addon App-of-Apps, hosted identity,
external vaults and off-host DR. The laptop uses explicit pinned bootstrap,
local scoped access, private consumer inputs and a separate local recovery
copy. Moving addon reconciliation to Argo would require a reviewed transfer
that retires the previous writer first.

## Handoff information

The [isolated local consumer profile](../isolated-local-consumers.md) adds an
explicit project-neutral target alongside the retained Perfeng compatibility
profile. Sharing this provider does not imply sharing Perfeng benchmark workers.
Its local observation report preserves this v0 handoff; it is not a generic
cross-provider schema or proof of capabilities listed as unqualified.
The [delegated Argo capability](../delegated-argo.md) separates provider-owned
shared APIs/controllers from consumer-owned namespaces, desired state and templates.
Controller readiness, native authorization/execution, sign-in and durable evidence
are distinct claims and must be reported separately.
The [network profile](../networking-and-ingress.md) adds pinned policy enforcement
and Gateway APIs only on fresh targets. Consumers retain policies/routes/TLS
ownership. Controller health, actual traffic/TLS evidence and OS/browser trust
are separate claims; a loopback local listener does not qualify non-local ingress.
The [database/storage capability](../database-and-storage.md) separates provider
operators/shared APIs and retained storage from consumer database, credentials and
backup/restore ownership. Local Retain semantics, request accounting, actual
filesystem capacity, off-cluster recovery and workload identity are separate
claims. Opt-in database namespace authority requires native admission and quota
checks; unselected Argo delegations keep their original permissions.

Every supported substrate must make the following non-secret information
available to its consumer and to operators:

| Category | Required information |
|:--|:--|
| Identity | Stable substrate name, provider profile and infrastructure revision |
| Access | Dedicated kubeconfig path and exact context name |
| Kubernetes | Server version and supported node operating systems/architectures |
| Nodes | Verified scheduler envelope, separately labelled raw machine capacity, enforced node limits and relevant taints/placement limits |
| Storage | Default or named dynamic `ReadWriteOnce` StorageClass and retention behavior |
| Network | Cluster DNS result and outbound-network expectation |
| GitOps | Argo CD version, namespace and controller readiness |
| Optional capabilities | Argo Workflows version, namespace and controller readiness when installed; ingress, load balancer, external secrets and other explicitly qualified features |

The handoff must not contain credentials, kubeconfig bytes, Terraform state,
provider account secrets, Kubernetes Secret data or sensitive billing details.
The implementation may initially expose this information through bounded
status output. A committed machine-readable schema is deferred until two real
implementations prove stable shared semantics.

For capped isolated kind nodes, `rawMachineCapacity` is a machine observation,
not an allocatable guarantee. Handoff/health must verify `schedulerEnvelope`
against enforced Docker budgets after daemon/eviction reservations. Inflated
legacy reports fail closed; correction is an explicitly approved operation,
never a side effect of observation. See [node capacity](../node-capacity.md).

For a [registered recovery qualification](../registered-kind-targets.md#qualify-a-disposable-recovery-target),
the handoff carries the registration key, cluster name and live kube-system UID
together. The provider reports neutral substrate capability, source revision,
exact context and the location of authorized private access and audit evidence.
The environment uses that identity to bind its own workload, authority and
status qualification. Replacing the cluster invalidates the previously
verified handoff.

## Compatibility and first import

The first local-kind implementation must preserve the existing Perfeng
identities:

- substrate name: `perfeng-local`;
- Kubernetes context: `kind-perfeng-local`;
- dedicated kubeconfig: `.local/perfeng-local.kubeconfig` at the consuming
  workspace boundary.

Preserving these values avoids replacing the cluster, persistent volumes,
Secrets or Argo CD resources merely because lifecycle code changes repository.
The source import preceded the [Perfeng cutover](../../README.md#perfeng-selection).
The consumer's locked launcher remains the entry point.

Consumers pin a reviewed immutable infrastructure release or revision. They do
not execute an unreviewed branch or infer compatibility from repository layout.

The [physical host admission gate](../host-admission.md) accepts product-neutral
resource bounds and observes native Linux memory and physical storage. Its receipt
is a fresh budget snapshot, not cluster ownership or installed acceptance. The
[dedicated minimal-demo lifecycle](../minimal-bootstrap.md#qualification-boundary)
implements bounded creation. Generic isolated commands refuse it. A cold
bootstrap result cannot establish network, database or workload readiness.

## Failure contract

Infrastructure commands distinguish at least:

- invalid configuration or unsupported capability;
- missing prerequisite or credential;
- target identity or ownership mismatch;
- provider or cluster unavailability;
- timeout or cancellation;
- partial apply requiring inspection; and
- internal implementation defect.

A failure leaves enough non-secret evidence to identify the target, completed
phase and safe next inspection. It does not rotate credentials, replace state,
delete resources or widen access as an automatic recovery.

## Security and cost boundary

- Credentials enter only through documented private channels and remain out of
  command arguments, logs, plans and Git.
- Network and IAM defaults are deny-by-default and least privilege.
- Apply and destroy verify the exact account/project/compartment, region,
  state/backend and substrate identity.
- A zero-cost profile rejects unapproved resource classes and sizes before
  apply. Budget alerts are delayed detection, not enforcement.
- Provider inventory and billing eligibility are checked after a live change.
- Free-tier capacity failure does not authorize a paid fallback.

## Evolution

Provider-specific fields remain in provider-specific output unless multiple
consumers need common semantics. A machine-readable handoff schema belongs in a
neutral contract boundary only after local kind and one cloud implementation
demonstrate it. Breaking changes require a versioned transition and consumer
compatibility evidence.
