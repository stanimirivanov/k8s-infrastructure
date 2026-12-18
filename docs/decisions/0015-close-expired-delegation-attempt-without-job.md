# ADR-0015: Close an expired delegation attempt without an accepted Job

- Status: Proposed
- Date: 2026-12-04
- Related work: [FleetIQ deployment recovery rehearsal #156](https://github.com/stanimirivanov/fleetiq-deploy/issues/156)

## TL;DR

- Close an expired attempt only after proving that no eligible CREATE
  produced or can still produce a Job.
- On the opted-in registered kind profile, verify audit coverage before
  starting the launch window.
- Operations records the outcome through the existing withdrawal flow.
- Require separate proof of withdrawal on a fresh disposable target.

## Context

An expired launch window can leave an attempt unresolved. The provider
withdraws launch access and retains its exact-Job observer because a CREATE
admitted before cutoff could still produce a Job. The retained observer
blocks a fresh attempt. In the FleetIQ rehearsal, Kubernetes rejected the
operator's only observed CREATE because it arrived after cutoff.

The original #156 late denial is a regression fixture. It proves neither
safe closure of the complete window nor recovery of an accepted Job.
[Later #189 evidence](https://github.com/stanimirivanov/fleetiq-deploy/issues/156#issuecomment-7446504896)
records a different case on disposable targets. A lost response followed
an accepted CREATE and the operator recovered that same Job. The reported
integration commit `26a020afd65f16d2c00ad3bbf2e53438e3e2fb32` belongs to
FleetIQ Deploy. That exercise cannot validate the no-Job rule or authorize
consumer cutover.

## Decision

The [implemented withdrawal path](../minimal-delegation.md#close-an-expired-registered-attempt)
can close an expired attempt without an accepted Job on an opted-in target.
[Offline fixtures](../../tests/test_withdrawal_audit.py) exercise the rule.
The decision to adopt it remains open.
After cutoff and confirmed withdrawal of launch access, it may close the
attempt only when it can prove that no Job was accepted and no eligible
CREATE could still produce one. The provider records that outcome before
releasing the observer. With insufficient proof the attempt stays unresolved
and the observer remains in place. A subsequent launch requires a fresh
reviewed attempt.

## Evidence and initial scope

Start with opted-in registered kind targets using the
`kind-recovery-qualification` profile. Operations must verify the live target,
the provider's audit policy and the reviewed launcher identity. Other
profiles retain the existing unresolved behavior until their audit coverage
is qualified.

Reserve the reviewed Job's exact namespace and name at admission on supported
targets. Only the reviewed launcher may CREATE the reserved Job. The
reservation applies even if the request omits the attempt marker. The
reviewed launcher still must satisfy the marker, template and cutoff checks.
Verify that audit covers every permitted path to the name, including any
permitted launcher impersonation. If coverage cannot be established, retain
the observer and leave the attempt unresolved.

Require continuous, provider-owned Kubernetes audit evidence from before
arming through confirmed launch revocation. Account for all potentially
eligible CREATEs, including requests that started before the cutoff and
finished later. A definitive rejection before persistence can support
closure. A verified interval with zero eligible CREATEs can also support
closure after confirmed revocation. An audit gap, identity mismatch,
timeout or request with an uncertain result leaves the attempt unresolved.

Initial support requires a single verified audit log file and API server
process throughout the proof interval. Rotation or an API server restart
during that interval leaves the attempt unresolved and preserves the
observer.

When trusted audit records an accepted CREATE, retain its server-assigned
Job UID. The existing terminal withdrawal path applies if the exact Job and
its owned Pods can be verified. If the Job is absent or its identity
conflicts, preserve the observer, surface the recorded UID to Operations for
manual reconciliation and block a fresh launch.

## Withdrawal and receipt

Operations uses the existing explicit withdrawal command with the original
reviewed operation and exact registered target. The provider evaluates the
evidence under the target lock. An interrupted withdrawal can resume with
the same reviewed operation. Inconclusive evidence leaves the observer in
place.

A completed withdrawal receipt distinguishes closure without an accepted
Job from the other withdrawal paths. It binds that reason to the registered
target identity, reviewed attempt digest, audit interval and proof digest.
Operations retains the underlying audit in private custody. The receipt
gives consumers the disposition without exposing raw audit.

Use an explicit version for the new closure receipt and preserve the
existing format for other outcomes. Keep existing receipts readable. Update
FleetIQ's withdrawal reader under #156 to accept the new version before
using the new provider revision in the rehearsal.

## Preflight and qualification

On an opted-in target, verify the audit policy and record the provider's
audit starting point before starting the launch window. Leave launch access
closed if either check fails.

Qualify on a fresh disposable target. Exercise an unused window with zero
eligible CREATEs, a definitively denied CREATE that permits closure, and an
in-flight CREATE that requires retaining the observer. Verify that a different
identity cannot create the reserved Job even with the attempt marker omitted.
Use the archived late denial from FleetIQ #156 as a regression fixture. The
archived event on its own cannot establish a complete attempt interval.
Keep the existing FleetIQ rehearsal target stopped.

After provider qualification, run the normal and lost-response cases with
the independent FleetIQ operator and have both commands ready before
arming. Verify one accepted Job per case, recovery of the original Job
without resubmission, and execution and projection verdicts within 15
seconds. Stop before FleetIQ #100.

## Alternatives and consequences

Continuing to retain every unresolved observer would require another target
even when the previous attempt is provably empty. Releasing it based on Job
absence alone could admit a fresh attempt while an earlier CREATE can still
produce a Job. The chosen rule preserves the boundary between the attempts.
