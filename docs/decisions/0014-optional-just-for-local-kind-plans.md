# ADR-0014: Optional just interface for registered local kind plans

- Status: Proposed
- Date: 2026-11-28
- Related work: Infrastructure #81, #87 and #88
- Proposes to supersede in part: [ADR 0001's operator tooling for registered local kind planning](0001-repository-boundary-and-tooling.md)

## TL;DR

- Discover the optional recipes with `just --list kind` on Linux AMD64.
- Use `just kind plan TARGET ENVIRONMENT` or the shared Bash launcher.
- Review the private plan before separately approving apply. Keep the
  original plan for verification.

## Context

[ADR 0001](0001-repository-boundary-and-tooling.md) anticipated Go Task.
[ADR 0013](0013-declarative-kind-provisioning.md) proposes OpenTofu for
new registrations. Operators need discovery without duplicating lifecycle
logic in a task file. [Issue #81](https://github.com/stanimirivanov/k8s-infrastructure/issues/81)
counts embedded orchestration as scripting.

## Decision

Offer these optional [recipes](../../clusters/local-kind/registered-kind/mod.just)
for [registered targets](../registered-kind-targets.md).

| Operation | Invocation |
|:--|:--|
| Save a private plan | `just kind plan TARGET ENVIRONMENT` |
| Apply an approved plan | `just kind apply TARGET ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC` |
| Resume verification | `just kind verify TARGET ABSOLUTE_PLAN_PATH` |

`TARGET` is the registered owner/target key. `ENVIRONMENT` is the reviewed
environment checkout. The [root aliases](../../justfile) use the same
arguments. The [adapter](../../clusters/local-kind/registered-kind/adapter.just)
preserves the caller's working directory and sources the shared
[launcher](../../clusters/local-kind/registered-kind/run.sh).
Without Just, run `bash clusters/local-kind/registered-kind/run.sh plan TARGET ENVIRONMENT`.
Both routes [dispatch](../../clusters/local-kind/registered-kind/lib/registration.sh)
to the reviewed [registered provider](../../src/k8s_infrastructure_provider/registered/__init__.py)
for locking, identity checks and saved-plan evidence. Use the same plan
and apply receipt across interfaces.

The [legacy procedure](../local-kind-opentofu.md) applies only to
[revision 86ddee7](https://github.com/stanimirivanov/k8s-infrastructure/tree/86ddee734de4903136459f7c6369d3610c1f7242).

Pin the maintained `casey/just` 1.59.0 Linux AMD64 musl archive to the
repository's SHA-256. It is distributed under CC0-1.0. The installation
verifies the archive before executing the binary. Its operational boundary
is the task invocation, and the documented native commands provide a
replacement path. [Release](https://github.com/casey/just/releases/tag/1.59.0) ·
[Versioned source](https://github.com/casey/just/tree/1.59.0) ·
[Checksum pin](../../clusters/local-kind/iac-pilot/just-linux-amd64.sha256).

## Alternatives

Direct Bash invocation keeps Just optional. GNU Make serves engineering
checks. Adding Go Task would require another installation and another
set of forwarding commands.

## Consequences and verification

Run `make kind-plan-check` with the pinned Just binary. The
[route fixtures](../../tests/test_kind_just_routes.py) compare recipe
discovery to launcher help and exercise argument forwarding without
touching a cluster. See the [offline gate](../development/registered-kind-lifecycle.md#run-the-offline-gate)
and [qualification limits](../../README.md#status).
