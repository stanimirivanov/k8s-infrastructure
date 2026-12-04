# Architecture decisions

## TL;DR

- ADRs record durable decisions about ownership, state, security, cost,
  compatibility, providers, foundational tools or topology.
- Accepted ADRs are immutable history; supersede them with a new ADR.
- Reserve the next number immediately before opening the pull request and
  resolve collisions by taking the next available number.

## Index

| ADR | Status | Decision |
|:--|:--|:--|
| [0001](0001-repository-boundary-and-tooling.md) | Accepted | Establish the repository boundary and initial tool choices |
| [0002](0002-verified-resource-metrics.md) | Proposed | Provide verified-TLS resource metrics with explicit certificate operations |
| [0003](0003-install-namespaced-argo-workflows.md) | Proposed | Install a pinned namespaced Argo Workflows substrate for finite releases |
| [0004](0004-isolated-local-consumer-profiles.md) | Proposed | Add project-neutral isolated local consumer identities while preserving Perfeng |
| [0005](0005-delegated-consumer-argo.md) | Proposed | Delegate isolated Argo controllers, shared APIs and constrained release authority |
| [0006](0006-isolated-network-and-gateway.md) | Proposed | Bootstrap fresh policy-enforcing networking and consumer-owned trusted Gateway routes |
| [0007](0007-local-database-and-retained-storage.md) | Proposed | Qualify local retained storage and provider-owned database operators with explicit consumer namespace authority |
| [0008](0008-capped-kind-node-allocatable.md) | Proposed | Correct capped kind scheduling envelopes and separate repair from resource enlargement |
| [0009](0009-explicit-retained-profile-transition.md) | Proposed | Require an explicit journaled transition for enlarged retained consumer profiles |
| [0010](0010-disposable-transition-test-profile.md) | Proposed | Separate disposable memory-transition tests from full-installation qualification |
| [0011](0011-pin-local-argocd-redis-image.md) | Proposed | Pin the Perfeng local Argo CD Redis source and pull policy while preserving image content |
| [0012](0012-support-linux-development-hosts.md) | Accepted | Support Linux development hosts. |
| [0013](0013-declarative-kind-provisioning.md) | Proposed | Provision new registered kind targets with OpenTofu and bind bootstrap to the live UID |
| [0014](0014-optional-just-for-local-kind-plans.md) | Proposed | Offer optional pinned just commands for compatible local kind plans |
| [0015](0015-close-expired-delegation-attempt-without-job.md) | Proposed | Close an expired delegation attempt once no Job acceptance is proven |

## Numbering under concurrent work

1. Inspect this index and `docs/decisions` immediately before creating a branch.
2. Reserve the lowest unused four-digit number in the issue or pull request.
3. If another change lands with that number first, rename the unmerged ADR to
   the next unused number and update all references in the same change.
4. Never renumber an accepted ADR.

An ADR states context, decision, alternatives, consequences, compatibility,
security/operations and validation. It does not contain task-specific handoff
instructions.
