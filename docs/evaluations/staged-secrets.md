# Staged secrets comparison

## TL;DR

- Evaluate Gitleaks 8.30.0 and detect-secrets 1.5.0 on identical synthetic staged text.
- A clean result requires successful input preparation and a valid, consistent report.

## Acceptance criteria fixed before measurement

Require zero missed positive files, zero benign files flagged and zero
out-of-scope findings in three repeat runs per patch. Require identical
finding locations, no sentinel disclosure in captured streams or reports,
and median scan time below two seconds per candidate for the mixed patch.
Require clean empty and benign controls, detected mixed input and explicit
incomplete outcomes for missing repositories or tools, failed subprocesses,
timeouts, malformed or contradictory results and diagnostic errors.
Neither checkout ignore files nor Git text conversion may affect input.
Require a new network namespace with only a down loopback interface.
Any failed criterion rules out adoption. Passing would still require
separate review of real staged edits and operational integration.
