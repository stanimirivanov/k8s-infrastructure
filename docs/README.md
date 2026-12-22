# Documentation map

## TL;DR

- Start with [the harness](development/harness.md) for setup and verification.
- Use [engineering standards](development/engineering-standards.md) for Python,
  infrastructure, state, security, and cost rules.
- [Choose a profile](profile-chooser.md) by owner and capability. Check
  [status](../README.md#status) and [project shorthand](../GLOSSARY.md).
- Read [the capability contract](architecture/substrate-capability.md) when
  changing the boundary with a consumer.

## Contributor guides

- [Product intent](../INTENT.md) and [disposable pilot measures](quality-requirements.md).
- [Development map](development/README.md) for testing, capability APIs and CI recovery.
- [Report a vulnerability privately](../SECURITY.md#reporting-a-vulnerability).
- [Security and cost](development/engineering-standards.md#security-networking-and-cost),
  [publisher keys](development/dependency-policy.md#review-or-rotate-a-release-key)
  and [supply-chain response](development/dependency-policy.md#supply-chain-response).
- [Evaluation index](evaluations/README.md) for historical results and limitations.
- [Architecture decisions](decisions/README.md) and imported [kind](migrations/local-kind-history-import.md) and [Argo CD](migrations/argocd-history-import.md) history.

## Operator runbooks

| Task | Read first |
|:--|:--|
| Review Kubernetes support or replace a retained cluster | [Kubernetes maintenance](kubernetes-maintenance.md) |
| Changing infrastructure code or target safety | [Engineering standards](development/engineering-standards.md) |
| Hand off local addons, credentials and recovery | [Local handoff](architecture/substrate-capability.md#local-handoff) |
| Changing the substrate/consumer handoff | [Capability contract](architecture/substrate-capability.md) and [ADR index](decisions/README.md) |
| Reviewing the provider target for the FleetIQ demo book | [FleetIQ demo target contract](fleetiq-demo-target-contract.md) |
| Prepare a reviewed private minimal-demo attempt | [Cold-host preparation](minimal-preparation.md) |
| Minimal-demo capped creation and cold-bootstrap qualification | [Minimal bootstrap](minimal-bootstrap.md) |
| Minimal-demo staged Cilium, traffic and TLS qualification | [Minimal network](minimal-network.md) |
| Physical host memory/disk admission | [Host admission](host-admission.md) |
| Capped kind scheduling capacity and full-installation sizing | [Node capacity](node-capacity.md), [ADR 0008](decisions/0008-capped-kind-node-allocatable.md) |
| Approved FleetIQ full-installation design and retained transition | [Transition plan](migrations/fleetiq-full-installation-transition.md), [ADR 0009](decisions/0009-explicit-retained-profile-transition.md) |
| Retained full-profile transition and recovery tooling | [Operating procedure](retained-profile-transition.md) |
| Minimal disposable memory-transition tests | [Test profile scope](retained-profile-transition.md#minimal-disposable-testing), [ADR 0010](decisions/0010-disposable-transition-test-profile.md) |
| Deliberate disposable transition interruptions and explicit recovery | [Interruption qualification](transition-interruption-qualification.md) |
| Disposable scheduler/restart proof | [Capacity qualification](capacity-qualification.md) |
| Create, reuse or remove a first disposable cluster | [Laptop installation](isolated-local-consumers.md#first-disposable-installation) |
| Use the existing Perfeng lifecycle | [Local-kind guide](local-kind.md) |
| Operate or qualify a registered kind target | [Registered kind targets](registered-kind-targets.md) |
| Reviewed legacy OpenTofu deployment | [Local kind with OpenTofu](local-kind-opentofu.md) |
| Declarative kind pilot and retained provisioning sign-off | [Operations rehearsal](kind-iac-rehearsal.md) |
| FleetIQ or another isolated local consumer | [Isolated consumer guide](isolated-local-consumers.md), [ADR 0004](decisions/0004-isolated-local-consumer-profiles.md) |
| Argo CD installation | [Local Argo CD guide](local-argocd.md), [Redis source decision](decisions/0011-pin-local-argocd-redis-image.md) |
| Delegated Argo for isolated consumers | [Delegated Argo guide](delegated-argo.md), [ADR 0005](decisions/0005-delegated-consumer-argo.md) |
| Policy-enforcing CNI and trusted local HTTPS | [Networking/ingress guide](networking-and-ingress.md), [ADR 0006](decisions/0006-isolated-network-and-gateway.md) |
| Database operators, retained local storage and recovery boundaries | [Database/storage guide](database-and-storage.md), [ADR 0007](decisions/0007-local-database-and-retained-storage.md) |
| Minimal-demo database controller resources, certificate issuance and restart qualification | [Minimal-demo database controller qualification](minimal-database.md) |
| Minimal-demo namespaces, operation identity and retained-filesystem qualification | [Minimal-demo delegation](minimal-delegation.md) |
| Bounded node, container and physical-host resource evidence | [Minimal-demo resource peaks](minimal-resource-peaks.md) |
| Minimal-demo Argo controller suspension and restoration | [Minimal-demo Argo lifecycle](minimal-argo-lifecycle.md) |
| Argo Workflows installation | [Local Argo Workflows guide](local-argo-workflows.md), [ADR 0003](decisions/0003-install-namespaced-argo-workflows.md) |
| Resource Metrics API or kubelet serving certificates | [Verified resource metrics](resource-metrics.md), [ADR-0002](decisions/0002-verified-resource-metrics.md) |
| Optional shared registry checks for tenant B | [Private GHCR qualification, evidence and recovery](private-ghcr-qualification.md) |

This map routes readers to technical guidance. [AGENTS.md](../AGENTS.md) selects
the installed Matt Pocock workflow; [CONTRIBUTING.md](../CONTRIBUTING.md) owns
technical verification and external-operation constraints.
