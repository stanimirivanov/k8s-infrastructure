# ADR-0017: Review Kubernetes support and replace targets explicitly

- Status: Proposed
- Date: 2026-12-22
- Decider: Infrastructure repository owner
- Related work: [#433](https://github.com/stanimirivanov/k8s-infrastructure/issues/433) and [#446](https://github.com/stanimirivanov/k8s-infrastructure/issues/446)

## TL;DR

- Review upstream patches monthly and begin successor review 90 days before end of life.
- Qualify a fresh target before recommending a new baseline.
- Preserve existing consumer selections until their owners approve cutover.

## Context

A digest makes a node image reproducible after upstream support ends.
The image, kubelet checks, addons and capacity policy evolve together. A
consumer may run an older provider archive long after a new profile ships.
[ADR 0009](0009-explicit-retained-profile-transition.md) proposes retained
resource changes only. It offers no Kubernetes upgrade mechanism.

## Decision

Adopt the [maintenance and replacement procedure](../kubernetes-maintenance.md).
Infrastructure reviews releases monthly, triages ordinary patches within
seven days of release and reviews urgent advisories immediately. Compare a
supported patch with a supported successor using immutable inputs. Begin
successor review at least 90 days before end of life. Record the shortlist
by maintenance start and the promotion or fallback decision at least 30 days
before end of life. If already inside a deadline, escalate immediately.
Revisit blocked decisions weekly with a named owner and dated mitigation.

The repository owner approves a new baseline per qualified profile. Operations
stops new installations on an unsupported minor and escalates retained use
for isolation or retirement. A consumer owner separately controls data,
application acceptance, pin changes and rollback. This proposal changes no
existing ADR, immutable selection or execution authority.

## Alternatives

- Automatically follow new tags. This would bypass review of image provenance,
  compatibility and consumer identity.
- Upgrade retained nodes in place. The existing journal cannot recover a
  control-plane upgrade or migrate node-local volumes.
- Keep the original pin indefinitely. A repeatable build alone cannot supply
  missing upstream fixes.

## Consequences and validation

Fresh replacement requires spare capacity, a tested backup and a bounded
rollback window. Where the laptop cannot safely host both targets, defer
until an approved capacity or downtime plan exists. Preserve private state
and issue new access for the replacement.

Require offline profile, rendering, skew, refusal and archive checks before
separately approved disposable readiness, DNS, PVC, controller and restart
checks. A successful provider run cannot prove a consumer restore. Record
unsupported combinations explicitly and keep the last reviewed rollback
route until consumer acceptance and separately approved retirement.
