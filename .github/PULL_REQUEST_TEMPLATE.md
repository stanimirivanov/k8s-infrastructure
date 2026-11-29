## Summary

Closes #

Describe the problem and resulting behavior using the smallest useful diagram,
diff sketch or tree. Link the owning issue and relevant milestone.

Provider/account/region and target identity; state ownership, compatibility, credentials, network/IAM and cost effects. Record authorized external operations, rollout, recovery, rollback and destroy implications.

## Evidence

- **Before:** Reproduction, output or previous behavior.
- **After:** Verified result and exact commands.
- **Changed protected paths** (see CODEOWNERS). List the paths or write `None`.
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
