# Development map

## TL;DR

- Use [contribution policy](../../CONTRIBUTING.md) and [engineering standards](engineering-standards.md) for requirements.
- Start with [verification tiers](harness.md#verification-tiers) for local work. No live target is needed.
- Use [operator runbooks](../README.md#operator-runbooks) for target operations and [dated evaluations](../evaluations/README.md) for historical results.

| Task | Start here | Recovery or limit |
| --- | --- | --- |
| Install and run checks | [Harness](harness.md) | [Local repairs](../../harness/README.md) |
| Test a change | [Package gate and focused tests](testing.md) | [Timing and order](testing.md#unit-timing-and-independence) |
| Measure mutations | [Optional replay](mutation-testing.md) | [Investigate a failure](mutation-testing.md#investigate-a-failure) |
| Change provider code | [API reference](capability-api.md) and [adapters](scripts-refactor.md) | [Installed replay](testing.md#installed-package-checks) |
| Verify a consumer pin | [Archive comparison](provider-consumer-pin-qualification.md) | [Prior observations](../evaluations/consumer-pins.md) |
| Trace registered kind | [Lifecycle and fixtures](registered-kind-lifecycle.md) | [Operator recovery](../registered-kind-targets.md#recover-a-stopped-operation) |
| Report a suspected vulnerability | [Private disclosure](../../SECURITY.md#reporting-a-vulnerability) | Keep sensitive details out of issues and PRs. |
| Maintain dependencies | [Policy](dependency-policy.md) and [publisher key rotation](dependency-policy.md#review-or-rotate-a-release-key) | [Supply-chain response](dependency-policy.md#supply-chain-response) |
| Investigate CI | [Hosted checks](ci-recovery.md) | [Workflow rollback](ci-recovery.md#restore-a-workflow-step) |
