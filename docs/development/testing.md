# Contributor testing

## TL;DR

- Follow the [test ownership rules](engineering-standards.md#test-design) and run `make test` after bootstrap.
- Each package needs 90% statement and 90% branch exit coverage. Timing is advisory.
- The [mutation threshold](mutation-testing.md) is opt-in. See [past measurements](../evaluations/coverage.md) for different scopes.

## Offline package gate

Run `uv run --locked --offline --no-sync python -m pytest -q -m "not integration" --disable-socket`
for unit tests, Hypothesis properties and doctests, or
`uv run --locked --offline --no-sync python -m pytest -q -rs -m integration`
for local programs and loopback fixtures. The latter requires the
[verification tools](harness.md#pr-quality-verification).
Neither selection alone qualifies coverage. Keep network asset checks,
pinned Just and Argo overlay qualifications and live operations separate.

Use `@pytest.mark.integration` for new local process or loopback cases.
The [suite plugin](../../harness/tests/suite.py) marks mixed legacy
modules together so native unittest discovery still works. Other cases
run with sockets disabled. The socket guard applies to the pytest process.
External commands need their own offline fixture boundaries.

`make test` erases old coverage data, measures the two selections with
distinct contexts and combines Python child data. The
[gate](../../harness/coverage_gate.py) compares the JSON inventory to all
Python files under `src/k8s_infrastructure_provider` and
`src/k8s_infrastructure_qualification`. It requires measured branches,
both contexts and a child executing the public Job assertion. No lines
are excluded. Inspect `.local/coverage/report.json` for missing lines and
branch exits. Children that clear their environment or skip interpreter
startup can still escape measurement. The install gate checks editable
and wheel behavior separately. The archive gate uses native discovery.

## Unit timing and independence

`make test` runs each selection once. The unit line reports elapsed time from
pytest configuration through session finish, including collection. The
60-second reference is advisory. A slow pass stays green. A failure stops
Make before integration, with no retry. The full PR timeout still applies.

For a separate observation run
`uv run --locked --offline --no-sync python -m pytest -q -rs --disable-socket --unit-feedback -m "not integration"`.
Repeat explicitly in a fresh process. Add `--unit-order-seed=395` to shuffle
the selected cases with a local random generator. This changes only order,
leaving test data generation alone. Reuse the same seed and selection to
reproduce the order. Append a single pytest node ID to investigate in
isolation. Keep the original failure output before any follow-up.

[Unit feedback](../../harness/tests/feedback.py) appends one run to
`.local/unit-feedback/history.sqlite3`. The `runs` table records order seed,
seconds, exit code, completeness and comparison context. Join `results.run`
to `runs.id` for the node ID, outcome and phase. The first failing phase
wins, including a failed subtest or teardown. No captured logs, exception
text or environment dump enter this database. Use non-sensitive test IDs.
Keep the database local and preserve it with the original failure log when
investigating an inconsistent result.

Compare only complete runs with identical selected IDs, Git revision
(or archive), Python source and lock/configuration fingerprints, Python,
pytest, OS/kernel, architecture, coverage mode and explicit Hypothesis seed.
Keep other inputs such as data fixtures and local tools unchanged. The
summary reports cases with both passes and failures, the first failure run
and failures divided by executions. Skips are separate. A partial selection
or interrupted run cannot clear a previous failure. A clean pair of runs
does not establish that a test will always pass.

## Capability checks

Use the [API reference](capability-api.md) for inputs and failure contracts.
For registered changes use the [offline fixture gate](registered-kind-lifecycle.md#run-the-offline-gate).
The [consumer archive gate](provider-consumer-pin-qualification.md#automated-offline-gate)
runs in integration. Stage the reviewed Git objects before going offline.

### Verify minimal-demo Argo

Run `uv run --locked --offline --no-sync python -m pytest -q tests/test_minimal_argo.py tests/test_minimal_argo_assets.py tests/test_minimal_argo_recovery.py tests/test_minimal_argo_evidence.py tests/test_minimal_argo_cycle.py tests/test_minimal_argo_worker.py tests/test_argo_overlays.py`.
Use the staged kubectl for local Kustomize rendering. The fixtures
interrupt scaling, replace controller UIDs, drift grants and repeat a
completed restore. The [installation replay](../../harness/tests/fixtures/installation/replays/minimal_argo.py)
runs the lifecycle, recovery, evidence and manifest suites against the selected checkout and
each installed package during `make package-check`. The [cycle replay](../../harness/tests/fixtures/installation/replays/argo_cycle.py)
checks both coordinator origins with the same staged provider. It exercises
a private Git archive, a conflicting Python path, worker exit and timeout,
out-of-order samples and retained failure journals. These checks use no live cluster.

### Verify the Workflows pilot

Run `uv run --locked --offline --no-sync python -m pytest -q tests/test_workflows.py tests/test_workflows_provider.py tests/test_package_inputs.py`.
The worker reads fixture streams with the reviewed namespaced documents
and reduced CRD schemas. Staged bytes and worker transfers exercise the
16 MiB limit and adjacent sizes. Matching digests with changed permissions
or resources must fail before apply. `make package-check` repeats the
operator tests outside the checkout with editable and wheel installs, a
competing provider and omitted sources. Keep real upstream verification
in the separate `workflows-asset` job.

### Verify the resource metrics package

Run `uv run --locked --offline --no-sync python -m pytest -q tests/test_resource_metrics.py tests/test_metrics_provider.py`
and `make metrics-check` with the pinned Helm. Use `make package-check`
to compare installed and staged chart renders and replay synthetic approvals,
identity changes and Secret handoff from outside the checkout.
The core wheel can preview. Live commands require the `tls` extra.

### Verify physical host admission

Run `uv run --locked --offline --no-sync python -m pytest -q tests/test_host_admission.py tests/test_host_policy.py tests/test_host_observer.py tests/test_minimal_preparation.py`.
Use synthetic boot and cgroup data, temporary directories and GNU `du`.
No Docker daemon or Kubernetes credentials are required.

`make package-check` compares editable and wheel installs with the selected
checkout, tests missing modules and schema, and changes each measured file
independently. Replay prior receipts using their original archive. Keep
the host tooling digest separate from the minimal-bootstrap source digest.

### Replay the historical OpenTofu pilot

Run `uv run --locked --offline --no-sync python -m pytest -q tests/test_iac_pilot.py tests/test_pilot_boundaries.py`
and [initialize the offline module](../kind-iac-rehearsal.md#setup) for
`make iac-pilot-check`. The latter validates profile plans without Docker.
The fixture suite exercises private receipts and recovery with native
commands replaced. Neither check authorizes a live rehearsal.

`make package-check` runs the same fake lifecycle against editable and wheel
installs and staged sources from a separate directory. It checks missing
reviewed files, older pilot receipts without a state path, retained UID
approval, changed plan bytes, and recovery after a lost apply response.

### Replay the pinned Argo CD bootstrap

Run `uv run --locked --offline --no-sync python -m pytest -q tests/test_argocd*.py`.
These tests block subprocess creation and inject command responses. Compare
the preview with two simulated bootstraps and check UID drift, namespace
handoff, rollout failure and redaction of oversized Pod lists.

`make package-check` repeats the provider cases against editable and wheel
installs and staged sources from a separate directory. It verifies that a
competing installation cannot replace missing reviewed modules. Also run
the [Perfeng archive replay](provider-consumer-pin-qualification.md#automated-offline-gate)
when changing the pinned entry points.

## Verify a Python migration

After `make bootstrap`, compare with the reviewed base before editing and
again before handoff. Replace `origin/main` with the exact base SHA for a
replay. No fetch or cluster access is performed by these checks.

```sh
REFACTOR_BASE=origin/main uv run --locked --offline --no-sync python -m harness check script-sprawl
make package-check
make verify
```

For [cluster inputs](engineering-standards.md#declarative-cluster-tree),
the same gate checks all tracked and unignored paths, including new providers.
It allows non-executable regular YAML and JSON mappings or sequences, SHA-256
lists and native `.tf`, `.tofu`, `.tfvars` and `.hcl` files. It rejects links, executable
modes in Git or on disk, interpreter headers, task files and changes to
frozen registered-kind paths. The old launcher retains its executable bit.
Inventory registration alone grants no exception.

This is a structural check. It looks for common OpenTofu execution hooks
without interpreting HCL. Review embedded commands, generated inputs and
the meaning of each change. Keep native format, validation, plan and
profile tests. The guard never executes the files it inspects.

### Python adapter contracts

The [sprawl check](../../harness/sprawl.py) compares committed, staged and
unignored working changes with the reviewed Git revision. It reads staged
Python blobs separately, even if the working copy was restored. The default
base is `origin/main`. A missing base gives incomplete verification. Set
`REFACTOR_BASE` to an available reviewed commit in a single-branch clone.
The PR workflow supplies the base SHA.

| Boundary under `scripts/` | Reviewed contract |
| --- | --- |
| Commands and workers | The base [manifest](../../harness/manifest.toml) identifies operational and verification commands, workers and the two harness compatibility commands. Preserve their dispatch, arguments, dependencies and interpreter. Editing the candidate manifest cannot unfreeze them. |
| Import-only routes | Preserve the base import targets, aliases, order, module identity and exports. Direct imports from the same module may be split or joined without changing bindings. |
| Migration-only implementation | Existing definitions are frozen until extraction. An unregistered implementation may become a file containing only same-name imports of its public definitions from public provider or qualification packages, with or without the checkout `src.` prefix. Put new helpers and decomposition in the package. |
| New module or reverse dependency | New legacy Python files fail even when import-only. The checkout Import Linter contract forbids dependencies from `src` to `scripts`, including indirect imports. |

For [#466](https://github.com/stanimirivanov/k8s-infrastructure/issues/466)
the owner approved only the parser extraction in the
[minimal delegation caller](../../scripts/providers/local_kind/minimal_demo/delegation/cli.py).
Infrastructure owns the [argument contract](scripts-refactor.md#checkout-command-arguments).
The exact old and new file hashes admit the switch to
`cli.delegation_parser` in both staged and working comparisons.
All other edits stay frozen. Retire this transition after the baseline
advances and FleetIQ archive replay passes. Roll back the parser and
caller together and rerun the adapter and delegation tests.

The check compares syntax trees, ignoring formatting, comments and module
docstrings. It never imports the candidate. A matching import spelling
does not establish that the symbol exists, that its behavior is equivalent
or that removal is safe. Run the [caller report](scripts-refactor.md#generate-caller-evidence),
package tests and pinned archive replays. Review dynamic references manually.
For changes outside these shapes, keep the boundary frozen until an explicit
contract revision identifies the caller, owner, replacement, removal
condition and rollback, with positive and refusal fixtures. Do not refresh
the comparison base to approve a change. See the
[disposable comparisons](../../harness/tests/test_adapter_contracts.py).

The package gate stages the source and competing checkout packages, plants
excluded fixture modules, checks the wheel allowlist and runs Import Linter
on the unpacked distribution. The wheel check rejects implementation files
without a leading underscore and resolves each public package's `__all__`.
The assets probe checks both exact export sets, named alias identities
and rejection of a leaked worker export. The staged test runs the four
asset-check commands and both original worker protocols with a conflicting
installed worker. It also checks missing reviewed sources. For new exports, document the caller, data requirements
and removal condition for any adapter. Extend the appropriate behavior
probe before changing the approved set. The minimal wheel checks network
pin admission and refuses unexpected fields with process creation trapped.
The matching preview and original worker cases live in
`tests/test_network_pins.py`.

For the [native audit witness](capability-api.md#registered-native-audit),
the gate replays synthetic creation, collection and refusal through the
installed and staged packages. It checks the registered collection command's
exit status and diagnostic, and removes reviewed modules one at a time
with the installed package present. Import Linter protects the offline
projection and scope. Ruff excludes `urllib.request` while allowing local
URL parsing. The focused fixtures cover
[private collection](../../tests/test_registered_audit.py),
[the witness](../../tests/test_audit_witness.py),
[qualification](../../tests/test_registered_qualification.py) and
[delegation withdrawal](../../tests/test_withdrawal_audit.py).

When adding a capability, update the exact wheel inventory and both
installed export probes in the [installed package checks](#installed-package-checks).
Add a protected contract in `pyproject.toml` for the new package's private
modules. Use `as_packages = false` when only the facade itself may import
a module. Add pure checks to the offline contract, which follows indirect
imports too. The asset compatibility module composes workers. The offline
publisher check knows nothing about transfer errors. The manifest adapter
maps its failures to the existing public categories.

Extend [the disposable regressions](../../harness/tests/test_package_quality.py)
with an invalid edge and run `uv run --locked --offline --no-sync python -m unittest harness.tests.test_package_quality`.
These tests inject violations in temporary directories. The clean wheel
then proves the positive case in `make package-check`. Mypy reads the
project configuration explicitly because its working directory is outside
the checkout. Ruff checks the [local package rules](engineering-standards.md#local-check-map) on `src/` and rejects blanket
or unused suppressions. The isolated cognitive check disregards `noqa`.

Ruff PLC2701 checks private imports in launchers and adapters. For example,
use `from k8s_infrastructure_provider.assets import fetch_assets` in an
installed caller. Reviewed checkout adapters use the same export through
`src.k8s_infrastructure_provider.assets` to preserve the selected revision.
The provider cannot import qualification.
Neither package may import `scripts`, `harness` or `tests`. Replay staged
execution separately when a launcher or worker changes. Run the
[registered fixture gate](registered-kind-lifecycle.md#run-the-offline-gate)
for registered changes. Its baseline fixture runs the launcher's Python command,
including the staged driver, argument parsing and receipt writer. It replaces
the cluster identity lookup and storage probes in the disposable fixture.
Use the driver's fixture tests for Job, claim, failure and recovery behavior.

### Installed package checks

Run `make package-check` to exercise [the two unittest entry points](../../harness/tests/installable_package.py).
They share temporary sources and a caller outside the checkout. The editable
case also checks the locked staged runtime without a project install. The
wheel case checks exact contents, strict types on unpacked code, transfer
without extras and the installed commands with extras. Both exercise a
competing reviewed checkout, shadowing, missing sources and uninstall.

Keep shared [input staging](../../harness/tests/installation/fixtures.py),
[missing source cases](../../harness/tests/installation/missing.py) and the
[reviewed wheel inventory](../../harness/tests/installation/wheel.py) in
`harness/tests/installation/`. Maintain independent expectations for
[public exports](../../harness/tests/fixtures/installation/exports.py),
[wheel transfers](../../harness/tests/fixtures/installation/transfer.py) and
[competing sources](../../harness/tests/fixtures/installation/shadow.py).

1. Follow [the network replay](../../harness/tests/fixtures/installation/replays/network.py).
   Add a Python file under `harness/tests/fixtures/installation/replays/`.
   Guard execution so collection has no side effects. Ruff and ty check the
   program directly. Reuse ordinary suites for behavior.
2. Register its path as `installation-replay` in `[inventory.python]` in
   [the manifest](../../harness/manifest.toml). The package gate compares
   replays with the directory and rejects missing, extra or empty entries.
   The separate `installation-probe` files run at specific installation
   stages. The sprawl report counts test fixtures separately from commands.
3. Each replay uses a fresh isolated interpreter in the same installation.
   Import the installed API before inserting the reviewed root supplied as
   the first argument. Verify origin, refusal and success. Transition runs
   twice. Cold start, staging and peak sampling share a bootstrap and digest.
4. Run `uv run --locked --offline --no-sync pytest -q harness/tests/test_installation_inventory.py`
   for the omission cases, then run `make package-check` for both installations.

The [minimal network replay](../../tests/test_minimal_network_run.py)
uses the same local Helm chart as the shared Cilium render tests. Run it
through the staged checkout and installed packages. A changed CRI reference,
oversized render, missing controller, interrupted rollout or failed TLS check
must leave the appropriate private checkpoint without claiming acceptance.
Simulated Kubernetes observations cannot qualify a live target.

The minimal database replay uses the installed provider and selected checkout
with offline Kubernetes responses. It checks all five controller replacements,
including a failed restart after drain, identity drift and certificate refusals.
The replay proves receipt handling and adapter behavior. Installed cluster
acceptance still requires an authorized qualification run.

### Test dependencies and complexity

`make check` runs the checkout import contracts with
`uv run --locked --offline --no-sync lint-imports --no-cache --no-logo harness/checkout.toml`.
The installed package contracts still run separately. Keep test inputs shared
by several suites in focused fixture modules. Support modules cannot import
a collected suite, even through a replay. Only registered installation replays
and the installation discovery probe may load suites as fixtures. Keep Python
fixture directories importable with `__init__.py` so Import Linter sees them.
The two engineering adapters `scripts.check_docs` and `scripts.repository_policy`
can call the harness.

In a Git checkout, rerun the comparison with
`uv run --locked --offline --no-sync python -m harness.complexity`. Use the same
reviewed `REFACTOR_BASE` as script-sprawl (default `origin/main`). A missing
base blocks the check. Source archives run the import contracts but cannot
provide Git comparison evidence.

The comparison measures changed and untracked Python files in `tests/` and
`harness/`, including `harness/tests/`, helpers and fixture programs. Ruff uses the project
limits of 10 for C901 and 30 for PLR0915. The cognitive complexity limit is
15 (CCR001). Inline suppressions do not change the result. For each rule, a
function over its limit may keep or reduce the score at the same path and
qualified name in the base. Renaming or moving it requires meeting the limit.
Once merged, a reduction lowers the ceiling and a resolved excess disappears.
To fix a failure, simplify the reported function or extract a cohesive
responsibility and rerun the comparison.

## Capped-node capacity regression controls

The existing unit gate verifies exact scheduler envelopes, host-sized legacy
rejection, two-node preflight, config/UID races and partial-restart refusal.
Linux CI additionally executes real shell fixtures for atomic replacement,
original-byte backup, stale-file/symlink rejection and private permissions.
These fixture tests do not claim live qualification. The tested
[sizing proposal](../capacity/fleetiq-full-installation.yaml) is never selectable.
Live scheduler/pressure and retained repair require a separately approved target.

The [capacity qualification](../capacity-qualification.md) adds offline regression
coverage for native scheduler evidence, positive controls, original-target and
fixture UID binding, failure retention and idempotent reconciliation. Its pure
preview runs in unit checks; actual scheduler and kubelet behavior requires a
separately approved disposable run outside the offline gate. It does not select
a larger profile or qualify the full application stack.

Priority admission regressions model the pinned Kubernetes behavior: the old
Pod-only `Never` policy is rejected, while a matching non-default PriorityClass
admits the non-preempting probes. Tests also reject stale/replaced classes,
policy drift, mismatching admission output and conflicting replacement races.
These test doubles do not count as a passing native admission/scheduler run.
