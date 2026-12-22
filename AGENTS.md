# Repository working agreement

## TL;DR

- Read `CONTRIBUTING.md` for technical verification and external-operation rules.
- Preserve infrastructure state, credentials, cluster identities and ownership
  boundaries.
- Keep infrastructure validation offline. Bound plan, apply and destroy.
- Run the exact repository checks and report their results honestly.

This is the concise, tool-facing entry point for contributors and coding
agents. Use [CONTRIBUTING.md](CONTRIBUTING.md#policy-language-and-sources-of-truth)
for policy terms and deviation evidence. Before external or destructive
actions, check the [authorization rules](CONTRIBUTING.md#external-operations-and-destructive-actions).

## Workflow authority

Use installed `mattpocock/skills` as the primary workflow for matching tasks.
Discover and load skills on demand. When workflows overlap, use the matching
Matt Pocock skill rather than a parallel workflow. Use other skills only for
capabilities not covered by that workflow or when explicitly requested.

Repository guidance supplies technical constraints, architecture boundaries and
verification requirements. Scoped `AGENTS.md` files are subordinate for workflow
decisions and add only module-specific constraints. Explicit user instructions
and host permissions remain authoritative.

## Before implementing or reviewing an issue

Follow the [outcome and evidence rules](CONTRIBUTING.md#agree-on-the-outcome).
Before editing, state the actor, scenario, baseline, expected change,
preserved behavior and failure case. For internal work, one sentence about
the unchanged contract and its regression check can suffice. At review,
flag any claim that goes beyond the observed result.

## Technical context

Read the applicable [documentation map](docs/README.md),
[engineering standards](docs/development/engineering-standards.md),
[ADRs](docs/decisions/README.md), provider guide and capability contract.
Use repository-local checks and preserve pre-existing work and infrastructure state.
Surface conflicts with accepted decisions rather than silently changing ownership.

## Repository responsibility

`k8s-infrastructure` owns project-neutral Kubernetes substrates, Argo CD
installation, generic capability qualification, provider infrastructure IAM
and cost guardrails. It does not own a consumer's workloads, application
credentials, release selection, data migration or product acceptance.

- Provider implementations remain explicit and independently understandable.
- Kubeconfig, Terraform state, credentials and generated plans remain outside
  Git.
- A consumer owns the desired state it submits to the installed Argo CD.
- No existing environment changes owner until its reviewed cutover passes.

## Infrastructure rules

- Infrastructure validation and preview MUST be offline and non-mutating.
- Plan, apply and destroy MUST be distinct. Apply and destroy MUST have explicit
  execution, an exact target and appropriate authorization.
- Operations MUST use dedicated state and kubeconfig paths, verify target
  identity, use bounded timeouts and leave safe diagnostic evidence.
- Credentials MUST NOT appear in arguments, logs, plans, fixtures or Git.
- Terraform/OpenTofu state, Kubernetes Secrets and provider credentials MUST
  NOT become cross-repository handoff artifacts.
- For billable providers, verify eligibility before apply and inventory and
  billing afterward. Budget alerts MUST NOT be treated as spending caps.
- Argo CD installation ownership is separate from ownership of Applications.

## Cluster definitions

Before changing `clusters/` or its launchers, read the
[declarative boundary](docs/development/engineering-standards.md#declarative-cluster-tree).
Keep host commands and task runners outside `clusters/`. Existing registered
paths are frozen for migration. Run the base-aware script-sprawl check.

## Refactoring Python

Read the [migration rules](docs/development/engineering-standards.md#python-migration)
before editing a capability. Delete duplicate work first. Put remaining
provider and qualification logic in their respective packages under `src/`.
Limit legacy paths to forwarding adapters. Run the base comparison and
the real installed and staged entry points before reporting completion.

## Quality and documentation

When adding or reviewing tests, use
[test ownership and design](docs/development/engineering-standards.md#test-design).
For a policy change, check [decision scope](docs/decisions/README.md)
and [supersession rules](CONTRIBUTING.md#documentation).

- Test observable behavior at the lowest boundary that proves it, including
  identity mismatch, stale state, timeout, partial failure and recovery.
- Keep parsing and validation independent of live provider or cluster access.
- Comments explain decisions and constraints, not syntax or lint findings.
- Long documents MUST follow the [summary rules](CONTRIBUTING.md#documentation).
- Operational changes and troubleshooting guidance change together.

## Verification

Select checks and manual evidence from the
[local check map](docs/development/engineering-standards.md#required-verification).
Follow the [verification and reporting procedure](CONTRIBUTING.md#verification-and-constrained-environments).

## Agent skills

### Issue tracker

GitHub Issues in `stanimirivanov/k8s-infrastructure`.
See [issue tracker](docs/agents/issue-tracker.md).

### Triage labels

Use the five configured roles. See [triage labels](docs/agents/triage-labels.md).

### Domain docs

Single-context glossary and repository-owned decisions.
See [domain docs](docs/agents/domain.md).
