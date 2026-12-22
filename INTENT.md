# Product intent

## TL;DR

- Developers, DevOps, Operations and agents should be able to use a supported
  Kubernetes environment on a Linux laptop from the public instructions alone.
- Preserve the operator's control of the target, data and recovery decisions.
- Start at the [operator quickstart](README.md#operator-quickstart). Evaluate
  changes against the [disposable installation pilot](docs/quality-requirements.md).

## Outcomes

A developer can choose the smallest suitable profile, discover what is
missing, preview its effects and recognize a working installation. DevOps can
repeat that installation from reviewed inputs and explain its resource cost
and capability limits. Operations can return in a fresh shell, identify the
same target, diagnose a stopped operation and safely resume or retire it.
An agent can determine each permitted next step without guessing from logs
or reading implementation code.

Prefer supported native tools and libraries. Keep the public path short,
including on subsequent runs. Measure work shifted to the user, additional
downloads and new dependencies alongside code removed. Keep the laptop
path usable without hosted approvals, external secret stores or off-host
services for recovery.

## Behavior to preserve

- Preview offline without credentials, host access or writes to managed
  state. Distinguish preview, explicit observation, staging and saved plans.
- Require explicit authority for live effects and separate authorization
  for destruction. A saved selection, a successful check or a previous
  approval cannot authorize a different action.
- Verify ownership and exact identity before mutation. Refuse ambiguity.
  Preserve private evidence on failure. Never recreate, adopt or delete a
  target to make a retry pass.
- Keep immutable consumer selections usable. Infrastructure owns the
  substrate. Consumers own workloads, application credentials, cutover and
  product acceptance. Follow the [capability boundary](docs/architecture/substrate-capability.md).
- Report the [level of evidence](README.md#status) for the actual operation,
  revision and profile. A controller becoming ready proves only that claim.

## Changing the contract

The repository owner decides changes to these outcomes. Identify the
affected scenario and the reason for a change before revising its expected
result. A different implementation can satisfy the same expectation.
Preserve [accepted decisions](docs/decisions/README.md) and follow the
[authorization rules](CONTRIBUTING.md#external-operations-and-destructive-actions).
This document grants no authority to operate a target.
