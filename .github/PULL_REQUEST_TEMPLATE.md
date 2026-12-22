## Summary

Closes #

Link the issue, milestone and applicable scenario. Summarize the actor's
expected outcome and preserved behavior with a small diagram or diff sketch.
Link any explicit owner decision changing intent or weakening acceptance.

Provider/account/region and target identity; state ownership, compatibility, credentials, network/IAM and cost effects. Record authorized external operations, rollout, recovery, rollback and destroy implications.

## Evidence

- **Before.** Link the expectations set before implementation. Give the
  baseline revision, inputs, observed behavior and failure case.
- **After.** Match each expectation to the command, result, evidence location
  and limits. Include refusals and unchanged effects. For routine internal
  work, a concise contract comparison and regression result suffice.
- **Operator scenarios, when applicable.** Compare reading, decisions and
  invocations. Separate observed outcomes from engineering checks, authorized
  live results and consumer adoption. Identify missing proof.
- **Python migrations, when applicable.** List the base revision, deleted
  duplication, installed API and remaining adapter callers with exit criteria.
  Map each acceptance criterion to an observed result. Include the sprawl
  comparison, wheel and staged entry-point checks, failures and skipped cases.
- **Changed protected paths.** For each changed path, find the last matching
  `.github/CODEOWNERS` rule in each revision (base and pull request). List the path
  if either revision's last matching rule is an explicit rule other than the
  repository-wide `*` default. Write `None` if no paths qualify.
- **Replaced checks.** For each replacement, show equivalent coverage of the
  same inputs, targets, and failure cases with before and after commands and
  results.

`make verify` and `make validate`; live acceptance only when explicitly authorized.

Checks not run, blocking conditions, and residual risk:

## Merge Danger

**Door:** one-way or two-way

**Blast Radius:** affected scope

Describe material compatibility, security and operational risks, limitations and
rollback. Evidence and checked boxes do not grant publication, merge or live
infrastructure authority.
