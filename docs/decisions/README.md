# Architecture decisions

## TL;DR

- ADRs record durable decisions about ownership, state, security, cost,
  compatibility, providers, foundational tools or topology.
- Accepted ADRs are immutable history; supersede them with a new ADR.
- Reserve the next number immediately before opening the pull request and
  resolve collisions by taking the next available number.

## Index

**Accepted** records govern their stated scope. **Proposed** rows name the
decision still awaiting the repository owner and any listed deciders.
Implementation, a successful run or consumer selection cannot change a
decision's status. See the [capability evidence](../../README.md#status).

[ADR 0012](0012-support-linux-development-hosts.md) supersedes only the
host clauses in 0001 and 0002. Linux is the supported development and CI
host. 0001 retains its historical Windows and Task references. [ADR 0018](0018-go-provider-cli.md) supersedes its initial tooling clauses.
Its historical Perfeng link now points to a moved record. See [Perfeng ADR 0004](https://github.com/stanimirivanov/perfeng-environment/blob/490b650dc8ea9a53fe98003693bab502ad021539/docs/adr/0004-separate-kubernetes-infrastructure.md).
ADR 0014 proposes a change to the Task direction. The implemented Just
interface does not settle that proposal.

| ADR | Status | Governing scope or pending owner decision |
|:--|:--|:--|
| [0001](0001-repository-boundary-and-tooling.md) | Accepted | Repository boundary and initial tools. [0012](0012-support-linux-development-hosts.md) supersedes host support only. |
| [0002](0002-verified-resource-metrics.md) | Proposed | Decide verified-TLS metrics packaging and explicit certificate operations. [0012](0012-support-linux-development-hosts.md) supersedes dual-host validation only. |
| [0003](0003-install-namespaced-argo-workflows.md) | Proposed | Approve the namespaced Workflows installation and its cluster-wide CRDs for finite releases. |
| [0004](0004-isolated-local-consumer-profiles.md) | Proposed | Adopt isolated consumer identities while reserving the existing Perfeng profile. |
| [0005](0005-delegated-consumer-argo.md) | Proposed | Set shared API ownership and delegated Argo release permissions. |
| [0006](0006-isolated-network-and-gateway.md) | Proposed | Choose fresh-target Cilium and the consumer-owned HTTPS boundary. |
| [0007](0007-local-database-and-retained-storage.md) | Proposed | Approve operator ownership, retained local storage and consumer recovery responsibilities. |
| [0008](0008-capped-kind-node-allocatable.md) | Proposed | Adopt capped-node scheduler envelopes and separate repair from enlargement. |
| [0009](0009-explicit-retained-profile-transition.md) | Proposed | Approve journaled retained transitions and explicit recovery. |
| [0010](0010-disposable-transition-test-profile.md) | Proposed | Limit the disposable successor to memory-transition tests. |
| [0011](0011-pin-local-argocd-redis-image.md) | Proposed | Ratify the local Redis digest and pull-policy exception already selected by Perfeng. |
| [0012](0012-support-linux-development-hosts.md) | Accepted | Linux development and CI. Replaces only the host clauses of 0001 and 0002. |
| [0013](0013-declarative-kind-provisioning.md) | Proposed | Adopt OpenTofu for new registered targets and bind bootstrap to the observed UID. |
| [0014](0014-optional-just-for-local-kind-plans.md) | Proposed | Decide whether optional Just recipes replace the planned Task interface for registered kind. |
| [0015](0015-close-expired-delegation-attempt-without-job.md) | Proposed | Approve proof requirements for closing an expired attempt without an accepted Job. |
| [0016](0016-bounded-kind-prestart.md) | Proposed | Decide whether to retain the operation-scoped kind adapter until stopped-node inspection is supported. |
| [0017](0017-kubernetes-maintenance.md) | Proposed | Decide the Kubernetes support review schedule and fresh replacement policy. |
| [0018](0018-go-provider-cli.md) | Accepted | Go installed provider CLI and shared Go module. Supersedes ADR 0001 tooling clauses only. |

## Numbering under concurrent work

1. Inspect this index and `docs/decisions` immediately before creating a branch.
2. Reserve the lowest unused four-digit number in the issue or pull request.
3. If another change lands with that number first, rename the unmerged ADR to
   the next unused number and update all references in the same change.
4. Never renumber an accepted ADR.

An ADR states context, decision, alternatives, consequences, compatibility,
security/operations and validation. It does not contain task-specific handoff
instructions.
