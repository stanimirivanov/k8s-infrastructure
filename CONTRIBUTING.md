# Contributing to k8s-infrastructure

## TL;DR

- Deliver one coherent, verified infrastructure outcome per issue and pull
  request.
- Use MUST, SHOULD and MAY as defined below.
- Proceed only on local, reversible assumptions. Stop for choices affecting
  state, cost, security, compatibility, ownership or external systems.
- Follow the installed Matt Pocock workflow within the user-authorized scope.
- Run the exact checks and report unavailable checks as not run, never passed.
- Preserve published milestone identities and extraction dependencies.

## Workflow authority

The root [AGENTS.md](AGENTS.md) routes work through installed `mattpocock/skills`.
For technical requirements, use this checkout even when working without an
agent or a sibling repository. Read
[issue tracker](docs/agents/issue-tracker.md), [triage labels](docs/agents/triage-labels.md)
and [domain docs](docs/agents/domain.md) for the selected skill's configuration.

## Policy language and sources of truth

- **MUST** and **MUST NOT** identify requirements. A deviation needs an
  explicit reviewer-approved exception recorded in the issue or pull request.
- **SHOULD** and **SHOULD NOT** identify strong defaults. A deviation is allowed
  only when its reason and trade-off are recorded.
- **MAY** identifies an optional choice.

These meanings apply to [AGENTS.md](AGENTS.md) and the
[engineering standards](docs/development/engineering-standards.md). Record
the affected rule, reason, trade-off and supporting evidence for each
deviation in the issue or PR. For an exception to a requirement, identify the approving reviewer.
Optional choices need no exception. Approval of a policy exception grants
no authority to operate infrastructure.

Procedures use ordinary imperatives. Lowercase guidance and examples do
not create another normative level. Check the linked policy to decide
whether a procedure applies.

| Concern | Canonical source |
|:--|:--|
| Workflow and issue operations | Installed `mattpocock/skills`, configured in [AGENTS.md](AGENTS.md) |
| Concise contributor and agent entry point | [AGENTS.md](AGENTS.md) |
| Infrastructure engineering standards | [docs/development/engineering-standards.md](docs/development/engineering-standards.md) |
| Task-routed documentation and verification tiers | [Documentation map](docs/README.md) and [harness](docs/development/harness.md) |
| Dependency admission and updates | [Dependency policy](docs/development/dependency-policy.md) |
| Architecture decisions | [docs/decisions](docs/decisions/README.md) |
| Substrate/consumer handoff | [docs/architecture/substrate-capability.md](docs/architecture/substrate-capability.md) |
| Cross-repository milestones | [Perfeng roadmap](https://github.com/stanimirivanov/perfeng-environment/blob/main/docs/roadmap/milestones.md) |
| Current responsibility and status | [README.md](README.md) |

The [local check map](docs/development/engineering-standards.md#local-check-map)
separates executable checks from review decisions. The Makefile and local
configuration define what actually runs. Contributors MUST surface conflicts
between them, written policy and accepted decisions. A passing check cannot
resolve such a conflict.

## Agree on the outcome

Before implementation, contributors MUST record in the issue or linked
work plan who is trying to do what, the starting revision and observed
behavior, what should change, what must stay true and one failure or
refusal case. For existing issues, supply only missing context. Link the
[product intent](INTENT.md) and the affected [pilot scenario and measure](docs/quality-requirements.md#acceptance-scenario)
when applicable. For a small internal refactor, one sentence can identify
the caller, unchanged behavior and regression check, including a bad input.

Set expectations before fixing the behavior. Describe what the caller can
observe independently of the proposed design. If a baseline cannot be
run safely, record the gap and how to obtain it. Changing intent or
weakening acceptance MUST wait for an explicit, recorded repository owner
decision covering the reason and trade-off. A passing test cannot grant it.

In the PR, pair each expected outcome with comparable before and after
observations, the command or procedure, evidence location and limitations.
Apply the [evidence rules and checkpoints](docs/development/engineering-standards.md#evidence-for-operator-outcomes).
Reviewers MUST leave unsupported claims unqualified and identify the
missing observation. Keep private artifacts local.

## External operations and destructive actions

Relevant read-only inspection MAY proceed. Filesystem, cloud, Kubernetes,
registry, GitHub and other mutations MUST stay within authorized scope.

- Infrastructure validation and preview MUST work offline without mutating
  managed resources. Dependency staging and advisory lookups are separate.
- A plan MUST leave managed resources unchanged. It MAY write reviewed local
  output only on explicit request.
- Apply and destroy MUST be separate, explicit, target-verified and bounded.
  State replacement, import, move, deletion, credential rotation and history
  changes MUST have explicit authorization and verified targets.
- Credentials MUST NOT appear in arguments, logs, plans, fixtures or Git.
  Partial operations MUST retain safe evidence for diagnosis and recovery.
- Live acceptance MUST have a named target and explicit authorization in
  the issue or from the owner. An offline pass grants no live authority.

## Verification and constrained environments

Contributors MUST run `make verify`, `make validate` and the
[applicable dedicated checks](docs/development/engineering-standards.md#dedicated-checks-and-human-review)
before handoff, subject to the reporting rule below. Start in a full Git
clone with the [local tools](README.md#development) on PATH and a locally
available comparison base (normally `origin/main`). No Deploy checkout is
needed. From the repository root, check prerequisites before bootstrap.

```sh
make doctor
make bootstrap
make verify
```

Bootstrap stages locked dependencies without installing the project.
Run `make verify` offline after staging. For final verification run
`make validate`, which includes `verify` and adds `make supply-chain`.
The latter may need registry and advisory access. See the
[verification tiers](docs/development/harness.md#verification-tiers) for
dedicated checks and fixtures.

If you set `KIND_TEST_JUST`, stage the
[historical Git fixtures](docs/development/registered-kind-lifecycle.md#run-the-offline-gate)
before running `make verify` or `make validate`. Even a full clone of
`main` can lack the qualified provider commit.

The handoff MUST distinguish passed, failed, skipped and **not run** checks,
including unrelated failures. For missing evidence, report the blocker,
safe attempts, results obtained, residual risk and where to finish the check.
Contributors MUST NOT weaken a check or present absent evidence as a pass.

## Documentation

Every long narrative document MUST contain `## TL;DR` immediately after its
title and status metadata. A document is long when it has at least 800 words,
more than five second-level sections, or is an architecture, security,
migration or operational guide readers consult selectively. Templates are
excluded.

The TL;DR SHOULD state purpose, reader, outcome and next action in three to
seven bullets. Operational changes MUST update troubleshooting guidance
in the same PR. Accepted ADRs MUST remain immutable. A genuine change of
decision MUST use a new [ADR](docs/decisions/README.md) identifying the
superseded scope. Update the index separately from the historical record.

## Pull request description

Use the [repository template](.github/PULL_REQUEST_TEMPLATE.md) with the
configured PR workflow. The PR MUST link the issue and report applicable
milestone, compatibility, security, operational and rollback effects.
Use Summary for behavior, Evidence for results and deviations, and Merge
Danger for residual risk and recovery.

Each pull request MUST list every changed protected path in Evidence. For each
changed path, find the last matching [CODEOWNERS](.github/CODEOWNERS) rule in
each revision (base and pull request). Include the path if either revision's
last matching rule is an explicit rule other than the repository-wide `*`
default. Write `None` when no paths qualify. GitHub code-owner review enforcement
is configured separately.

When replacing a check, the pull request MUST demonstrate equivalent coverage
with before and after commands and results for the same inputs, targets, and
failure cases.

## Completion report

Use the selected workflow's delivery format. Report changed behavior,
material limitations and the [verification results](#verification-and-constrained-environments).
