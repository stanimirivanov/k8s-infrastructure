# Choose a local Kubernetes profile

## TL;DR

- **New laptop sandbox with networking and database controllers?** Go straight
  to the [disposable walkthrough](isolated-local-consumers.md#first-disposable-installation).
  It creates no application database.
- **Existing target?** Keep the original owner, revision, profile, context and
  private state. Follow its registration or consumer lock first. If identity
  is unclear, stop. A matching name cannot establish ownership.
- **Only exploring?** [Discover commands offline](../README.md#discover-commands-offline).
  Rehearsal aliases do not select a sandbox or check host readiness.

## Consumer pin

| Selection | Owner and entry | Capacity, evidence and retirement |
| --- | --- | --- |
| `perfeng-local` | [Perfeng Environment](local-kind.md#current-ownership-boundary) operates the locked launcher. | Preserve the [reserved generator and SUT workers](local-kind.md#reviewed-profile). [Adopted at the recorded pin](../README.md#perfeng-selection). Only the consumer can authorize its pinned lifecycle to retire it. |

For the FleetIQ book use the [two recorded provider selections](fleetiq-demo-target-contract.md#select-the-provider-profile).
The direct demo and registered recovery rehearsal have different pins and
receipts. Neither permits replacing a retained installation.

## Isolated targets

Infrastructure supplies the lifecycle. The operator owns the private state
and the consumer owns workloads. Check the [six profile budgets](node-capacity.md#reviewed-profile-budgets)
and actual free capacity before execution. Engine minima do not guarantee
headroom. Ordinary kind bootstrap can exceed the later caps.

| Profile | Purpose and public entry | Evidence limit |
| --- | --- | --- |
| `isolated-network-local` | [First disposable installation](isolated-local-consumers.md#first-disposable-installation) with Cilium, Gateway, loopback HTTPS and optional database controllers. | Verify traffic, TLS and storage separately. Controller health cannot prove application recovery. |
| `isolated-local` | [Base cluster](isolated-local-consumers.md#offline-preview) with default kind networking. | Base readiness only. Do not rely on policy enforcement or Argo capacity. |
| `isolated-argo-local` | [Delegated Argo](delegated-argo.md) on a dedicated cluster with reviewed namespaces and permissions. | Verify access, denial and execution independently. No trusted ingress implied. |
| `isolated-network-full-local` | [Full installation sizing](isolated-local-consumers.md#full-installation-profile) with networking and larger node budgets. | Implemented. [Full installation remains unqualified](node-capacity.md#approved-complete-fleetiq-resource-design). |
| `isolated-network-transition-test-local` | [Disposable transition test only](retained-profile-transition.md#minimal-disposable-testing) for a fresh `qual-` network predecessor. | [Memory growth only](transition-interruption-qualification.md#evidence-and-remaining-gates). No CPU growth, full installation or interruption proof. |
| `minimal-demo` | [Prepare a capped qualification](minimal-preparation.md) on native Linux with fresh physical admission and first-start limits. | [Cold bootstrap only](minimal-bootstrap.md#qualification-boundary). Use the dedicated command even though generic help lists the profile. |

For **retained** network nodes use the [transition procedure](retained-profile-transition.md)
for approved enlargement. A profile flag cannot migrate state or change the CNI.
Resolve pending journals before retry or retirement. For separately approved
disposal use [confirmed isolated down](isolated-local-consumers.md#explicit-execution-and-handoff)
with the owned selection, except for `minimal-demo`, which requires
[dedicated cleanup](minimal-bootstrap.md#failure-diagnosis-and-explicit-cleanup).

## Registered targets

For a legacy deployment, stay on the [archived procedure](local-kind-opentofu.md)
at its recorded revision until the owner reviews cutover.

The environment owns the [declaration and pin](registered-kind-targets.md#declare-a-target).
Operations owns registration, OpenTofu state and saved plans. Check the
declared topology and [host headroom](registered-kind-targets.md#observe-host-readiness)
for the selected target. The three-node check is specific to Perfeng.
Isolated budgets do not apply. Require evidence for each registration and UID.

| Profile | Purpose and public entry | Evidence limit |
| --- | --- | --- |
| `kind-baseline` | [Neutral two-node baseline](registered-kind-targets.md#qualify-a-fresh-non-perfeng-target) for DNS, PVC and Argo CD checks. | Repeat bootstrap and data restoration need their own observations. |
| `kind-perfeng-checkout` | [Three-node checkout](registered-kind-targets.md#qualify-the-perfeng-checkout-profile) with Perfeng labels, Cilium and Gateway. | Database support is opt-in. This does not move the existing Perfeng pin. |
| `kind-recovery-qualification` | [Disposable recovery](registered-kind-targets.md#qualify-a-disposable-recovery-target) with networking, CNPG, Retain storage, Workflows and API audit. | [Lost-response recovery](../README.md#fleetiq-recovery) does not prove closure without a Job or direct demo acceptance. |

Retain the registration for kept nodes. Only disposable declarations permit
[a separately approved destroy plan](registered-kind-targets.md#save-and-apply-a-separate-destroy-plan).
Never delete individual containers to retire a registration.

## Rehearsal aliases

Infrastructure owns these historical OpenTofu routes. Check [three-node headroom](kind-iac-rehearsal.md#run-the-rehearsal)
before a live attempt. [Historical evidence](../README.md#capability-evidence)
does not qualify a new target.

| Alias | Purpose and public entry | Retirement |
| --- | --- | --- |
| `pilot` | [Disposable lifecycle rehearsal](kind-iac-rehearsal.md#run-the-rehearsal) for `perfeng-iac-pilot-74` and Argo CD. | Use the [reviewed pilot destroy plan](kind-iac-rehearsal.md#recovery-and-teardown). |
| `retained-434` | [Retained Environment rehearsal](kind-iac-rehearsal.md#prepare-the-retained-kind-plan-for-environment-434) for `perfeng-retained-434` and UID-bound bootstrap. | Destroy is refused. Preserve state and refer retirement to the original owner. |

## Keep the map current

Infrastructure reviews this map, [status](../README.md#status), links and
[terminology](../GLOSSARY.md) when a profile, alias, command, budget,
ownership boundary, consumer pin or qualification receipt changes. Check
external references at the cited revision and after repository moves.
Keep historical evidence scoped to its operation. Never publish private receipts.
