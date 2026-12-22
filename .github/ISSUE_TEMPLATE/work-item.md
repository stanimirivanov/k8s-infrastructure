---
name: Pull-request-sized work item
about: One coherent infrastructure, documentation, or architecture outcome
title: ""
labels: ""
assignees: ""
---

**Repository:** k8s-infrastructure

Milestone (when applicable):

## Goal

Before implementation, name the actor, task, starting revision and observed
baseline. What should improve or stay the same? Link the relevant
[pilot scenario and measure](https://github.com/stanimirivanov/k8s-infrastructure/blob/main/docs/quality-requirements.md#acceptance-scenario)
when applicable. A routine internal change can use one sentence.

## Scope

Bounded behavior, owning modules and explicit exclusions.

## Dependencies

Link blockers and parent work. Include cross-repository compatibility and rollout order.

## Acceptance criteria

- [ ] Define the observable result before the fix, independent of implementation.
- [ ] Specify a failure or refusal and what must remain unchanged.
- [ ] Contract, security and operational effects are addressed.

## Verification

How will the reviewer compare the baseline and result? Name the entry point,
inputs, checks and limitations. Separate offline evidence, authorized live
proof and consumer adoption. Link the owner's decision before changing
intent or weakening acceptance.
