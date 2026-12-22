# Disposable installation pilot

## TL;DR

- Evaluate the [product intent](../INTENT.md) on one new Linux AMD64
  `isolated-network-local` sandbox with networking and database controllers.
- Use the [walkthrough](isolated-local-consumers.md#first-disposable-installation)
  for operations. This page defines expected outcomes and how to measure them.
- Use the same starting conditions for each comparison. Report skipped,
  simulated and live evidence separately. No live operation is authorized here.

## Starting point

At [44a71b0](https://github.com/stanimirivanov/k8s-infrastructure/tree/44a71b04aff7282066f9da40d8492b08c72a52d0)
the walkthrough used three Python modules. After tool setup, private directory
creation and one Bash selection it required two previews, five creation,
installation and health invocations, then two separate removal invocations.
Reopening the shell required reconstructing the selection. The two initial
previews produced 151 lines combined in the staged review.

The walkthrough section alone contained 627 whitespace-delimited tokens,
243 before the first preview command (lines 18–124 and 18–59 respectively,
including Markdown and code). It also referred readers to Linux setup and
capacity guidance. These counts measure the length of the source.
No independent completion time, cold transfer count or live result was measured.

In a temporary checkout the optional command worked after the documented
project sync and disappeared on the next engineering bootstrap. The
[setup regression](../harness/tests/test_operator_setup.py) exercises the
revised separate environments with the staged uv cache. It launches the
installed rehearsal outside the checkout before and after repeat bootstrap,
then checks both actual sandbox previews from the checkout. The rehearsal
does not check laptop readiness. The test stops before live execution.

## Acceptance scenario

| Actor and starting condition | Expected outcome | Evidence and owner |
| --- | --- | --- |
| Developer with only the README and staged tools | Choose a disposable target, prepare once, repeat setup and preview the intended cluster and controller actions. No credentials, native cluster access or managed state changes. | Infrastructure runs the setup regression and [runbook tests](../harness/tests/test_runbook_commands.py). |
| DevOps with a constrained laptop | Distinguish engine minima from free headroom. Identify missing tools, assets, space or port conflicts before reservation. See approved effects before proceeding. | Infrastructure exercises missing and conflicting inputs in offline fixtures. Record unmeasured requirements explicitly. |
| Operator with separately approved phases | Observe the expected UID, base readiness and network and database controller readiness. Repeat with the same identity and no unexpected changes. | Operations records private receipts on an authorized disposable target. Traffic, storage restore and application acceptance need separate proof. |
| Operations returning after interruption | Restore selection, inspect ownership and phase, resume only the permitted action or stop with evidence. A conflicting identity or phase survives refusal unchanged. | Infrastructure injects interruptions around durable writes and external calls. Operations verifies approved live boundaries separately. |
| Agent given a malformed or ambiguous request | Refuse before effects. Return a bounded reason and permitted next step. Distinguish a missing prerequisite from missing authority. | Infrastructure captures actual exit status, stdout, stderr and unchanged state using controlled fixtures. |
| Operator retiring the sandbox | Preview loss scope. Require separate authority and exact confirmation. Verify absence before clearing ownership. Preserve evidence on interruption. | Infrastructure tests refusals offline. Operations records approved absence and any separately approved recreation with a new identity. |

## Measures

Infrastructure maintains these measures. The repository owner reviews
tradeoffs. The usability targets are provisional until an independent trial.
Never combine approval boundaries to meet a command budget.

| Measure | Target and method |
| --- | --- |
| UX-01, UX-02, DOC-01 | One task page and roughly 400 words or fewer of essential reading before preview. Count required detours, record setup separately, and report any source inspection or help needed. |
| UX-03, UX-04, UX-05, UX-06 | One primary command, no implementation module names, one selection usable after reconnect. Aim for at most three operator invocations from prepared inputs through healthy controllers. Count previews, checks and retries. Record setup and teardown separately. |
| UX-07, AI-01, AI-02 | Identify phase, expected result and safe next step. In machine mode parse a single structured response, with separate progress. Test exact inputs, refusals and redaction. |
| BOOT-01, BOOT-02 | Report detectable blockers before mutation. Repeat bootstrap without losing a supported command. Test clean and already prepared environments. |
| PERF-01, MAINT-01 | Compare cold and warm transfer counts, bytes and duration. Revalidate immutable inputs before reuse. Explain each special adapter, native alternative and removal condition. |
| LIFE-01, LIFE-02, LIFE-03, SEC-01 | Compare identity, effects, private permissions and retained evidence across repeat, interruption, recovery and removal. Require zero unauthorized effects. |

## Independent evaluation

Give an unfamiliar engineer and a fresh-context agent the task and public
entry point only. Start with staged tools and no credentials. Ask them to
choose a disposable route, preview it, identify the next approval and explain
how to handle a supplied interrupted-state fixture. Stop before live effects.
Record the revision, starting cache, pages opened, commands, decisions,
elapsed time, wrong turns, assistance and correct stops. Repeat in a fresh
shell. Use a separate trial for a cold setup.

For each measure report baseline, observation, limitation and the evidence
location. Keep private artifacts local. The owner decides whether to revise
the pilot or extend it after [independent evaluation](https://github.com/stanimirivanov/k8s-infrastructure/issues/445).
Keep the [offline scorecard](https://github.com/stanimirivanov/k8s-infrastructure/issues/306)
and [authorized disposable qualification](https://github.com/stanimirivanov/k8s-infrastructure/issues/307)
separate. A pending observation stays unqualified.
