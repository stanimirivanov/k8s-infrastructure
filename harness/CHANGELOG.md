# Harness changelog

## TL;DR

- Find hosted check migrations and their rollback instructions.
- Track changes to manual stages, the registry, and executable inventory.
- Review the entry for your check before changing how it runs.

## Bounded hosted verification

- Reserved separate staging, watchdog, cancellation and log publication
  time for kind planning, supply chain and release assets. The inventory
  rejects insufficient [hosted budgets](../docs/development/harness.md#hosted-verification-time-budgets).
  The local watchdogs and two lifecycle workers are unchanged.

## Provider Python coverage qualification

- Recorded the [provider-only coverage baseline](../docs/development/provider-coverage-qualification.md)
  and the effect of the dedicated fixtures for advisory use.

## Offline secrets scanner qualification

- Recorded [synthetic Gitleaks results](../docs/development/secrets-qualification.md)
  and kept the candidate advisory after observing misses, a false positive,
  and a scan error that returned success.

## Opt-in local hooks

- Added thin local adapters for the manual edit and commit stages.
- Documented adding and removing the adapters through existing editor, agent,
  and Git hook configurations.

## Hosted fixture staging

- Shared staging for the reviewed Just, kind, kubectl, kind provider and
  baseline Argo CD inputs.
- Kept the pinned OpenTofu installer configuration in one composite action
  and added its steps to the executable inventory.
- Preserved the native offline checks, the live rehearsal's private backend
  and target guards, and the prior job preparation for rollback.

## Release asset verification

- Routed the hosted release asset job through `make workflows-asset-check`
  using the harness. Recorded the native command and inventory for rollback.
- Preserved the job's pinned input checks, native render evidence, and failure
  status. Report missing uv or Helm as incomplete evidence when Make fails.
- Use `exec` in the hosted step so cancellation reaches the harness and
  stops the Make process group.

## Supply chain verification

- Routed the hosted supply-chain job through the existing `make supply-chain`
  lock and advisory checks and documented the native rollback command.
- Reported unavailable OSV advisory data as incomplete with native diagnostics
  and Make's exit status.

## Offline registered kind planning

- Routed the dedicated hosted step through `python3 -m harness check kind-plan`
  with the existing `make kind-plan-check` gate, fixture pins, and triggers.
- Recorded the prior command and inventory fingerprint for rollback.

## PR quality verification

- Routed the hosted aggregate verification step through the harness using
  `make verify` and documented how to restore the prior invocation.
- Retained the staged OpenTofu and pinned Argo CD render checks in the validation
  workflow.

## Trusted-base PR metadata

- Routed the hosted PR metadata job through the standard-library repository
  policy check and documented how to restore the previous invocation.

## Provider independence

- Added a dedicated CI job for provider imports, source digest parity, and
  native tests in a committed archive with `harness/` removed.

## Manual stages and executable inventory

- Added offline `edit` and `commit` stages that preserve native diagnostics and
  report unavailable checks as incomplete.
- Registered Python module commands, executable files, Make and Just targets,
  and workflow steps individually. The script-sprawl check reports unregistered
  entry points and changes to reviewed workflow commands.
- Validated required blocking stage checks and preserved native tool statuses
  with bounded runtime and output.
- Required a shared harness invocation for new CI verification steps while
  keeping the exact reviewed legacy verification steps.

## First release

- Added manifest discovery and lint, with guide and remediation references
  for the Markdown link and repository policy checks.
- Moved both checks and their tests into the harness.
- Preserved the legacy Python entry points and existing CI commands. Aggregate
  test discovery includes the harness suite, and native provider discovery
  can run in an archive with the harness removed.
- Clarified which harness commands validate the legacy adapter declarations.
- Documented the Python contracts and added a Markdown heading doctest to
  the existing unittest suite.
