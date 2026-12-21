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

## Decision and local alternative

**Unqualified for enforcement.** Both candidates missed planted values and
flagged a public identifier. Do not treat either tool's zero exit status as
clearance. No hook, stage, required dependency or repository setting changes.
Hosted push protection is **production-optional**. It cannot replace local
review before a commit leaves the laptop.

Review the staged paths with `git --no-pager diff --cached --name-status --no-ext-diff --no-textconv`.
Inspect the staged hunks privately with `git --no-pager diff --cached --no-ext-diff --no-textconv`
in an unrecorded local terminal. Check connection strings, assignments,
generated manifests, Kubernetes data and stringData, and partial edits.
Review binary and generated input separately. Stop if Git fails or any
content cannot be accounted for. Unstage a suspect file with
`git restore --staged -- <path>`, replace credentials with local references
and review the index again. Never paste the patch or scanner output into
an issue. Follow the [credential rules](../development/engineering-standards.md#security-networking-and-cost).

## Observations

Measured on Linux x86-64 on 2026-12-21 after recording the criteria in
`d937861`. Each row shows the median of three local process runs including
startup and report validation, excluding fixture preparation. Locations
were stable. All 18 scanner invocations completed without sentinel
disclosure or incomplete results. The benign cases recur in the mixed
patch and count once per row.

| Candidate | Patch | Misses | False positives | Median seconds |
| --- | --- | ---: | ---: | ---: |
| Gitleaks | Empty | 0 | 0 | 0.311 |
| detect-secrets | Empty | 0 | 0 | 0.129 |
| Gitleaks | Benign | 0 | 1/8 | 0.323 |
| detect-secrets | Benign | 0 | 1/8 | 0.143 |
| Gitleaks | Mixed | 8/14 | 1/8 | 0.342 |
| detect-secrets | Mixed | 2/14 | 1/8 | 0.160 |

Both missed a bearer value and Redis URL. Gitleaks also missed PostgreSQL
and MySQL URLs, three low-entropy assignments and a Secret with stringData.
Both flagged the public token-shaped identifier. The fixtures also cover
a PEM envelope, provider key shapes, inline suppression, Secret data, an
encoded patch, templates, references and digests. A file hit does not prove
a scanner decoded its contents.

[Failure controls](../../harness/tests/test_secrets_trial.py) produced
incomplete outcomes for absent and non-repository inputs, missing tools,
nonzero failures, timeout, excessive output, error text with success,
invalid JSON, duplicate keys, inconsistent reports and invalid metadata.
Injected disclosure on either stream was rejected with no operator output.
The isolated replay refused to start without namespace evidence.
A passing replay means measurement completed, even for an unqualified tool.

## Reproduce the comparison

Use the [original archive and digest](secrets.md#reproduce) to stage just
the Gitleaks binary. Verify the extracted binary with SHA-256
`8b6fd684fcd5b4ebe39b68abb072ce59e1063ce7ed4abd556157697845f1f088`.
Stage detect-secrets separately in a disposable Python 3.12 environment
using `uv venv --python 3.12 /tmp/trial-env` and
`uv pip install --python /tmp/trial-env/bin/python detect-secrets==1.5.0 certifi==2026.11.20 charset-normalizer==3.5.3 idna==3.22 pyyaml==6.0.5 requests==2.34.2 urllib3==2.8.1`.
Choose a fresh private path instead if that directory exists.
After [bootstrap](../../README.md#development), disconnect and export
`GITLEAKS` and `DETECT_SECRETS` as absolute executable paths.

Run `.venv/bin/python -m pytest -q --disable-socket harness/tests/test_secrets_trial.py`.
On Linux with unprivileged user and network namespaces enabled, run
`PARENT_NET=$(readlink /proc/self/ns/net) unshare --map-root-user --net .venv/bin/python -m pytest --tb=no -q -s -p no:cacheprovider harness/tests/staged_secrets.py`.
Treat unavailable isolation, launch failure or a missing measurement as
incomplete. Do not rerun with isolation removed.

The [replay](../../harness/tests/staged_secrets.py) checks the namespace
identity, interface list and loopback flags. It uses a private disposable
Git repository with committed, unstaged, untracked and partially staged
controls, hostile ignore/config sidecars and a text conversion trap.
[Input preparation](../../harness/tests/secrets_trial.py) disables external
diff and text conversion and verifies the exact staged paths and blob bytes.
Only those files enter the scanner directory. Gitleaks uses embedded rules,
an explicit empty ignore file and redaction. detect-secrets disables remote
verification and its inline allowlist filter. Child environments exclude
inherited Git configuration. Separate bounded streams are checked for
synthetic sentinels before interpreting JSON. Only fixture labels and
aggregates are printed.

This tests whole staged text blobs in a controlled repository. It does
not qualify arbitrary repositories, binary files, history, deleted files,
added-line attribution or silent scanner omissions. The
[original Git-mode failure](secrets.md#measured-results) remains relevant.
