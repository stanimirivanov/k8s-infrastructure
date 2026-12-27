# ADR-0018: Develop the installed provider CLI in Go

- Status: Accepted
- Date: 2026-12-27
- Deciders: Project owner
- Supersedes: ADR 0001, initial tooling clauses only

## Context and decision

The four-repository deployment programme has selected Go for all first-party executable code. Infrastructure owns its CLI, target policies, provider data and evidence. It imports the shared deployment-primitives Go module for mechanical verification and bounded operations.

Use a root Go module and an independently installed Linux CLI, `k8s-infrastructure`. Native provider tools remain separate reviewed prerequisites. Store profiles, release declarations and manifests as inert data. K1 begins with discovery, historical rehearsal preview, disposable selection and owner checks, and preflight against the staged store. See [the candidate guide](../development/go-provider-candidate.md).

An installed command may offer only reviewed Go routes. Stage cutovers by capability, preserving existing arguments, output contracts, ownership and recovery decisions. Supersede ADR 0001's interpreter and task-runner direction. ADR 0012 still governs Linux hosts.

## Alternatives and consequences

A mixed-runtime CLI would require both toolchains and preserve duplicate writer paths. A shared executable would add a separate runtime selection and deployment dependency to every consumer. Compile the reviewed Go library into each application instead.

The shared dependency must be an immutable reviewed revision with verified module checksums. The binary and reviewed data are installed separately. A release approval, consumer pin, live target transition, or retirement requires its own authority and evidence.

## Compatibility and security

Discovery and rehearsal preview are offline. Private state custody, exact selection, reviewed release digests, host admission, and separate operation approvals remain mandatory. No unported route can delegate to the former implementation. No capability transfers live ownership through this ADR.

## Validation

Repeat the [candidate verification and check transition](../development/go-provider-candidate.md) before adoption. Retain the former check guarantees and prove them with equivalent Go tests and independently installed acceptance evidence. The K1 implementation is tracked in [issue 484](https://github.com/stanimirivanov/k8s-infrastructure/issues/484).
