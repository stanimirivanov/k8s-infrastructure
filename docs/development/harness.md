# Kubernetes infrastructure engineering harness

## TL;DR

- Start with [local setup](../../README.md#development) and `make doctor`.
  Run `make bootstrap` once, `make verify` while editing, and `make validate`
  before handoff when current advisory data is available.
- Run `edit` or `commit` for focused offline feedback, or opt in to local hooks.
- `make verify` is offline after bootstrap and validates the reviewed local
  kind and Argo CD configuration without contacting a cluster.
- `make supply-chain` checks the lock and known vulnerabilities; advisory data
  may require network access.
- Live `--execute` commands are separate, target-specific operations governed
  by the [operating guides](../README.md).
- Report unavailable checks as not run under
  [CONTRIBUTING.md](../../CONTRIBUTING.md#verification-and-constrained-environments).

Database and [delegated Argo rendering](../delegated-argo.md#offline-controller-rendering) use kubectl v1.35.0 with Kustomize v5.7.1 on PATH.
The PR, provider archive and release asset jobs stage the checksum-pinned
client in a private directory before running checks. See
[controller overlays](../database-and-storage.md#controller-overlays) for local setup.
Both previews remain independent of kubectl.

Resource-metrics packaging additionally requires Helm v4.1.4. CI installs that
version on Linux. `make metrics-check` performs
strict offline linting/rendering and security assertions; `make verify` includes
it and the certificate/CSR/CLI regression tests. Rendering uses synthetic,
non-deployable values, never live certificate material. The explicit certificate
operations and real kubelet/aggregation TLS acceptance remain separate from CI.

### Verify the Workflows pilot

The [installed operator](../../src/k8s_infrastructure_provider/argo_workflows/__init__.py)
uses `Workflows(provider, kind).main(argv)` with the selected provider root
and its kind adapter. It reads the pinned release and namespace under
`clusters/local-kind/perfeng-local/addons/argo-workflows/`. Validation and
previews stay offline. Health calls the selected host without fetching.
Only bootstrap with `--execute` can apply. The CLI returns 1 for refused
inputs and 0 on success.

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

The [provider API](../../src/k8s_infrastructure_provider/resource_metrics/__init__.py)
binds `Metrics(provider, kind).main(argv)` to the selected kind identity,
context checks and private-stdin runner. It returns the command status.
`verify_chart(provider)` reads the selected checkout's release record,
synthetic values and chart, runs Helm lint and template and returns the
verified objects. It never deploys them. The `compat` namespace exists only
for the four historical modules and their fixtures. Retire those bindings
after the [Perfeng replay](provider-consumer-pin-qualification.md#metrics-preview)
and caller audit in #305.

## Verification tiers

| Tier | Command | Evidence and prerequisites |
|:--|:--|:--|
| Toolchain | `make doctor` | Check Git, GNU Make, uv 0.12.5, Python 3.12, Helm v4.1.4 and kubectl v1.35.0 with Kustomize v5.7.1 offline. |
| Setup | `make bootstrap` | Resolve `uv.lock` with the pinned uv. Network may be needed. |
| Inner loop | `make verify` | Formatting, repository policy, lint, types, unit tests, and local configuration checks. Uses installed dependencies offline. |
| PR quality | `uv run --locked --offline python -m harness check pr-quality` | Runs the full `make verify` target in the PR validation job. Requires Make, the locked environment, kubectl v1.35.0 and Helm v4.1.4. |
| Kind substrate | `make kind-baseline-check`, `make kind-recovery-qualification-check` and `make iac-pilot-check` | OpenTofu formatting, validation and plan-only tests with the [locked provider staged offline](../kind-iac-rehearsal.md#setup). Runs in the PR validation job. |
| Kind baseline Argo CD overlay | `make kind-baseline-argo-check` | Runs in PR validation. Set `KIND_BASELINE_KUBECTL` to the pinned kubectl v1.35.0 binary and `KIND_BASELINE_ARGO_INSTALL` to the staged upstream `install.yaml` at the overlay's pinned commit. The check verifies the manifest digest, renders locally, and checks ownership, seven controllers, and the Redis image and pull policy. |
| Registered kind lifecycle | `python3 -m harness check kind-plan` | Runs `make kind-plan-check` in the dedicated offline hosted job. See the [registered kind walkthrough](registered-kind-lifecycle.md#run-the-offline-gate) for the pinned Just binary and reviewed fixtures. |
| Provider independence | `uv run --locked --offline python -m harness check provider-independence` | Compare provider source digests and run native tests from an archive without `harness/`. Requires a Git checkout, the locked Python environment, kubectl v1.35.0 and Helm v4.1.4. |
| PR metadata | `uv run --locked --offline python -m harness check repository-policy --pr-event` | Run the hosted check against `GITHUB_EVENT_PATH` using the trusted base checkout and its locked Python environment. |
| Supply chain | `python -m harness check supply-chain` | Runs `make supply-chain` in the dedicated hosted job. Requires Make, pinned uv, and current advisory data, which may need network access. |
| Scheduled drift | `uv run --locked --offline python -m harness stage drift` | Repeats documentation and supply-chain checks with distinct findings and incomplete outcomes. See [scheduled drift](#scheduled-drift). |
| Non-live acceptance | `make validate` | Aggregate inner loop and supply-chain checks. |
| Live operations | See [local kind](../local-kind.md) and [Argo CD](../local-argocd.md) | Explicit `--execute`, selected state root, target checks, and separate authorization. |
| Release assets | `python -m harness check workflows-asset` | Runs `make workflows-asset-check` in the dedicated job. Requires kubectl v1.35.0, Helm v4.1.4 and HTTPS access to the approved upstream assets. |
| Isolated consumer Argo assets | `make delegated-argo-asset-check` | Verify pinned CD and Workflows bytes over HTTPS, then render ordinary and minimal controllers locally with kubectl v1.35.0. |
| Isolated network assets | `make network-asset-check` | Network-only integrity checks for Cilium/Gateway CRDs, real Helm v4.1.4 rendering, image/authority/resource checks; included in the existing asset job. |
| Database capability assets | `make database-asset-check` | Verify official CNPG/Barman/cert-manager and kind storage bytes, actual resource inventory, immutable images and controller bounds; included in the existing asset job. |

`make docs` remains an alias for `make docs-check` so existing contributor
commands continue to work. After repository policy, this target compares the
[profile budgets](../node-capacity.md#reviewed-profile-budgets) with the local
provider inputs and runs drift tests on disposable copies. The reduced checkout
for repository policy alone needs no provider sources.

The same target checks the [installation walkthrough](../isolated-local-consumers.md#first-disposable-installation)
and the [registered routes](../registered-kind-targets.md#use-just). It reads
active command blocks from the reviewed runbook inventory, parses arguments
with the actual Python parsers and compares registered examples with launcher
help. It never evaluates Markdown as shell input. Keep examples as simple
commands and add controlled fixtures for new array or placeholder forms.
Keep historical commands in archived blocks. Run the
[Just gate](registered-kind-lifecycle.md#run-the-offline-gate) for actual
recipe forwarding and wrong-target refusals.

The supply-chain, PR metadata, and release asset checks run in separate jobs.

Use `python -m harness list` to discover available checks and their stages.
The [repository checks guide](../../harness/README.md) covers individual
invocation, manifest lint, and provider-only test discovery.

## Install the library slice

`make bootstrap` prepares the dependency-only environment used by the legacy
launchers and repository checks. It installs the checked-in lock, including the
optional TLS and registered-declaration requirements used by checkout commands.
Run library installations in a separate Python environment. The wheel's core
dependency set and its optional capability extras are declared in
`pyproject.toml`. Build tools are locked in the `build` group, and `mutation`
is opt-in. The mutation workflow is tracked in
[#269](https://github.com/stanimirivanov/k8s-infrastructure/issues/269).

After bootstrap, `make package-check` builds an sdist and a wheel from temporary
sources and installs the project both ways using the staged uv cache. It
runs the public APIs from a separate working directory with isolated Python,
checks the wheel contents and strict typing, and uninstalls each copy.

For an editable install after staging dependencies, set
`UV_PROJECT_ENVIRONMENT` to an absolute path for a separate environment and run
`uv sync --locked --offline`. To install the built wheel, stage its locked
runtime environment with `uv sync --locked --offline --no-dev --no-install-project`
using a separate environment path, then use
`uv pip install --offline --no-index --no-deps --python ENV/bin/python WHEEL`.
Get the wheel with `uv build --offline` once the build backend is staged.

Use `k8s_infrastructure_provider` for object comparisons,
`k8s_infrastructure_provider.assets` for pinned downloads and manifest checks,
and `k8s_infrastructure_qualification.assert_job_completed` for a
caller-supplied batch/v1 Job observation. The assertion checks terminal conditions in the
supplied data. End-to-end qualification still needs the operator inputs and
evidence described in the selected runbook. The wheel includes the two library
packages, typing markers, kind storage YAML, database and Argo Kustomize
overlays and the detached CNPG signature. Signed releases require the
locked verifier in the `tls` extra. Release inventories and
runbook fixtures remain in the selected checkout. Operations inputs and state
remain in their existing owner-controlled locations.

Setuptools discovers the two package trees under `src/`. Both
`scripts.kube.objects` and the former helper path forward to the provider's
object API. Checkout commands import through the reviewed `src` namespace.
The wheel exposes the same implementation under its installed package name.

### Source selection and recovery

`k8s_infrastructure_provider.sources` takes an explicit source root.
`source_paths` includes Python under `scripts/` and nested code and data
under `src/`, excluding bytecode caches and build metadata. Minimal-demo
hashes these inputs with its profiles, release selections and lock.
The [admission tooling digest](../host-admission.md#results-qualification-and-recovery)
covers the admission package including its request schema and the bounded
scan runner. Unrelated provider edits change the workload digest alone.

`extract_reviewed_archive` checks the selected Git blobs with
`archive_errors` before preparation runs the original digest command.
Registered qualification and delegation stage the selected `src/` tree
when present and verify its bytes with Git. Older pins without that tree
keep their original launcher. The #324 transition replaces the earlier #323
hash pairs. Remove the launcher exception in #326.

For a new provider revision, generate a fresh digest and admission request.
Keep the original checkout, selection, private state and receipts for
recovery. Never edit a receipt to adopt a different revision. Follow the
[pinned replay](provider-consumer-pin-qualification.md) before proposing a pin.

### Verify physical host admission

Run `uv run --locked --offline --no-sync python -m pytest -q tests/test_host_admission.py tests/test_host_policy.py tests/test_host_observer.py tests/test_minimal_preparation.py`.
Use synthetic boot and cgroup data, temporary directories and GNU `du`.
No Docker daemon or Kubernetes credentials are required.

The [installed API](../../src/k8s_infrastructure_provider/host_admission/__init__.py)
uses `validate` and `evaluate` for offline decisions. Callers supply the
current boot ID and epoch time. `observe` and `host_id` are explicit Linux
reads. `main` preserves the CLI status and JSON receipt. `source_digest`
identifies the admission tooling. The core wheel can report boot identity.
Install the `host-admission` extra to evaluate requests. Missing validators
or schema data refuse admission with `missing-prerequisite`.

`make package-check` compares editable and wheel installs with the selected
checkout, tests missing modules and schema, and changes each measured file
independently. Replay prior receipts using their original archive. Keep
the host tooling digest separate from the minimal-bootstrap source digest.

### Registered declaration contract

`make package-check` runs the three runbook profiles and refusal cases
through `k8s_infrastructure_provider.declarations.validate_declaration`
in editable and wheel installs. Pass the selected local schema as
`schema=path`. Successful validation returns the original bytes. Refusals
raise `DeclarationError`. The core wheel reports missing dependencies,
and the `registered-declarations` extra enables offline validation.
The schema stays in the launcher checkout. Both installs also exercise
[preflight](registered-kind-lifecycle.md#follow-an-operation) without
each required file and run the installed console and module from a
different directory against the same disposable provider checkout.

### Registered reservations and receipts

The [registered package](../../src/k8s_infrastructure_provider/registered/__init__.py)
owns the following operations. The isolated launcher selects its own
`src` package before loading the private compatibility worker.

| Operation | Contract and caller |
| --- | --- |
| `register` | Direct, Just and installed dispatch select a provider, key, environment and private candidate. Return the registration path after a durable write or an identical retry. |
| `create_plan` | Under the registered lock, stage immutable inputs, run native planning and return the private review path. The lifecycle worker uses umask 077. |
| `saved_operation` | Verify a confirmed plan. Only an explicit tuple of digest, approver and UTC time selects apply. The selected checkout owns subprocess termination, pending journals and final evidence. |
| `plan_destroy` | Under the target lock, require a disposable declaration and registered UID, then save an encrypted plan and return its private review path. Only planning may create a key. |
| `destroy` | Require the saved path and a separate digest, approver and UTC time. Return the retired registration path only after a confirmed deletion, empty state and node absence. A pending attempt without confirmation requires Operations recovery. |
| `locked_target` | Python lifecycle callers hold this context across evidence and cleanup. Re-read the selected binding after the 15-second lock wait. Bash still owns FD 9 for Bash operations. |
| `observe_daemon`, `config_identity`, `live_uid` | Check the selected Unix endpoint, project the minified client identity and read the UID only after comparing both projections with state. Supply the original UID after first observation. |
| `read_receipt`, `write_receipt` | Read one private JSON object or replace exact private bytes under the caller's lock. The destroy key is opaque. Flush the file and parent directory before success. |
| `Refusal` | Safe policy diagnostics. The worker withholds raw parse errors, subprocess output and private contents. |

The sprawl gate accepts only the reviewed before and after Git blobs
for `run.sh` and `lib/registration.sh` in #325. The apply, teardown and
Argo CD libraries cannot return. Until #297 and #326 move qualification
and dispatch, the launcher holds FD 9 through database and CNI prerequisites,
the registered bootstrap worker and runtime cleanup. The installed
`bootstrap --provider CHECKOUT TARGET ENVIRONMENT` command enters the same
launcher. Replay the [registered gate](registered-kind-lifecycle.md#run-the-offline-gate)
and `make kind-baseline-argo-check` with staged inputs after a pin change.

### Installed asset contract

Import supported operations from `k8s_infrastructure_provider.assets`.
Its `__all__` defines the installed API. The caller supplies the reviewed
release inventory. One **pin** describes an expected URL, SHA-256 and,
where applicable, version. An **artifact** is one chart or manifest file.
A **release inventory** groups pins with the image and configuration
selections needed by a capability.

| Operation | Inputs and guarantees |
| --- | --- |
| `fetch_assets` | URL and SHA-256 pairs plus a byte limit produce **verified bytes** in request order. This checks transport and digest integrity only. |
| `verify_publisher_pin` | A reviewed pin yields a publisher name for an authenticated digest or `None` for digest-only inputs. Check the payload digest separately. Required proof or verifier failures stop admission. |
| `validate_network_pins`, `verify_network_asset`, `network_assets` | Validate declarations offline, check a staged Cilium chart, or fetch the selected chart and Gateway/Cilium CRDs. Staging returns chart bytes and the admitted API inventory. |
| `parse_database_asset`, `database_assets` | Verify staged bytes against a pin or stage the inventory using pins and image references. Both admit ordered, named resources after applicable publisher checks. |
| `parse_delegated_asset`, `delegated_argo_assets`, `shared_argo_apis` | Verify and decode a pinned manifest or inventory. Select reviewed shared CRDs and applicable priority class separately from the controller install. |
| `workflow_crd_names()` | Return the sorted tuple of eight CRD names for first-install ownership checks. The Workflows planner uses this inventory without downloading the release. |
| `validate_selection`, `validate_manifest`, `download_manifest` | Check an Argo Workflows selection, check staged bytes and topology, or fetch and validate the namespaced manifest. |
| `DatabaseRelease`, `database_labels`, `render_database`, `render_argo_controllers` | A database release groups artifact and image pins. Labels bind that release and consumer. Renderers turn **decoded resources** (ordered YAML mappings) and profile choices into **rendered output** (locally customized resources checked against the reviewed inventory). |
| `DownloadError`, `Failure`, `failure_evidence` | Catch a classified failure and retain its reason and a fixed phase without raw output. Invalid selections, content or render policy can also raise `ValueError`. |

Only fetch and staging operations need upstream access. Rendering uses local
kubectl v1.35.0 with Kustomize v5.7.1. The wheel supplies overlays, the
storage reference and the CNPG proof described above. Helm chart rendering
stays with the checkout. See [publisher policy](dependency-policy.md#addon-publisher-verification)
for the signed release and the digest-only inventory.

### Checkout compatibility

Use `from src.k8s_infrastructure_provider.assets import compat` in reviewed
adapters. Existing explicit imports from the assets package still resolve
to the same objects. Wildcard imports now include only the installed API.
Keep temporary names out of new provider code. Recheck pinned callers
before removing old imports in #305.

| Checkout caller | Compatibility names and exit condition |
| --- | --- |
| `scripts/capabilities/argo_workflows/cli.py` | Preserve the `scripts.workflows` inventory imports, including `CRDS` for delegated fixtures. `MAX_MANIFEST_BYTES` aliases the common manifest bound. Audit callers in #305. |
| `scripts/capabilities/network/assets.py`, `scripts/network_assets.py` | `GATEWAY_CRDS`, `NETWORK_MAX_BYTES`, `network_worker_output`, `write_network_worker` cover the old inventory, limit and private-file exchange through #282. The size constant remains for prior imports. |
| `scripts/capabilities/database/assets.py`, `scripts/database_assets.py` | `database_worker_output` and `write_database_worker` preserve the JSON exchange through #283. Both worker families share `read_release_declaration` and `worker_entry` until both migrate. |
| Database assets and `scripts/capabilities/delegated_argo/config.py` | `MANIFEST_MAX_BYTES` supplies the existing limit until #283 and #284. |
| Provider `runtime.evidence` | `assets.compat.AssetWorkerError` carries supervised failures until #282 and #283 retire the checkout workers. |
| `scripts/providers/local_kind/minimal_demo/bootstrap.py` | `sources.source_paths` discovers workload code and package data. The old asset tuple remains for compatibility only. |

Both parent worker calls require a reviewed checkout root with its original
launcher and source packages. A missing launcher raises `FileNotFoundError`
before process creation. The wheel excludes `scripts/`. Preserve the source
revision for existing receipts and use a fresh request for a changed digest.

## Shared Kubernetes and command operations

Import `reference`, `contains`, `fingerprint`, `quantity` and `Kubectl` from
`k8s_infrastructure_provider`. Object comparison and [exact resource
accounting](dependency-policy.md#kubernetes-quantity-decision) need no
command runner. CPU results are whole millicores and memory results are
whole bytes. Zero requires explicit permission.

Bind `Kubectl` to a dedicated kubeconfig, context and command callback.
The callback owns the process deadline, inherited lock and cancellation.
`run` accepts a Kubernetes List of documents or raw stdin. The request
timeout defaults to 30 seconds. Pass `None` only for existing commands
that manage their own timing. `create_identified` requires one response
with matching API version, kind, name and namespace and a nonempty UID.
On refusal, inspect the target before retrying a create.

Use `k8s_infrastructure_provider.runtime.checked_output` for byte-limited
reads with explicit argv, directory, environment, timeout and output limit.
It withholds stderr and never returns partial stdout. `terminate` is for
processes started in an owned session only. A drain timeout needs manual
inspection of retained child state. Use `phase` and `evidence` with fixed
phase labels to classify `CommandFailure`, `IdentityMismatch` and worker
errors. Keep raw exceptions and command arguments out of receipts.
`Failure` carries previously classified evidence across nested phases.

The pinned checkout uses `src.k8s_infrastructure_provider` to keep its
exception identities separate from any other installation. Keep
`scripts/kube/` imports for capacity and network callers, and
`scripts/providers/local_kind/kubernetes.py` for the target-bound runner
until their capability migrations.

Use `k8s_infrastructure_provider.perfeng.Lifecycle` with the reviewed
provider root, pinned name and image, and an injected runner. The profile
comes from the provider. The existing `--state-root` selects the consumer's
kubeconfig and defaults to the provider root. Pass the archive's `ACTIONS`
to `main` for the historical preview and execute interface. The package
harness replays the same fake tools against editable and wheel installs
and the selected checkout, including DNS failure and refused deletion.

`runtime.CommandRunner(COMMAND_TIMEOUT)` owns private stdin, environment
selection, progress and watchdog cancellation for the launcher and its
bootstrap callers. It bounds elapsed time and buffers output in memory.
Use `checked_output` for byte-limited reads. `runtime.kubectl_denial`
preserves the classified denial import used by minimal delegation.
`perfeng.compat` retains state and node checks for `scripts/local_kind.py`.
`scripts/runtime/`,
`scripts/process_tree.py`, `scripts/bootstrap_failure.py` and
`scripts/kubernetes.py` preserve prior imports for bootstrap, asset and
qualification callers. Audit remaining pins and imports in #305 before
removing these adapters. No consumer pin changes automatically.

### Replay the historical OpenTofu pilot

Run `uv run --locked --offline --no-sync python -m pytest -q tests/test_iac_pilot.py tests/test_pilot_boundaries.py`
and [initialize the offline module](../kind-iac-rehearsal.md#setup) for
`make iac-pilot-check`. The latter validates profile plans without Docker.
The fixture suite exercises private receipts and recovery with native
commands replaced. Neither check authorizes a live rehearsal.

`k8s_infrastructure_provider.pilot.main` takes the historical arguments,
reviewed provider root, checkout Argo CD adapter and bounded command runner.
It returns the original status and selects the target and lock internally.
`pilot.Argo` describes the selected overlay and namespace operations.
The pilot uses `argo_cd.Controllers` directly for inventory and waits.
`pilot.compat` keeps the historical Python imports. The pilot and profile
transition share the original journal encoding, digest and directory sync
via `runtime.records`. Registered plans have a different resource, backend
and approval contract. The import gate keeps both lifecycles independent.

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
the [Perfeng archive replay](provider-consumer-pin-qualification.md#offline-replay-evidence)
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

In Git checkouts, `make verify` runs the sprawl check. It includes untracked, staged and committed changes. It rejects
new Python files, new function or class names and per-file executable statement
growth under `scripts/` and `clusters/`. Imports and docstrings are excluded
from the statement count. Review tests and helpers by [behavior and
ownership](engineering-standards.md#test-design). The comparison defaults to
the local `origin/main`. A missing or invalid base returns incomplete verification.
For a single-branch clone, set `REFACTOR_BASE` to an available reviewed
commit before running the check or `make verify`. The PR workflow supplies
the base SHA. Check the actual diff for policy
hidden in existing functions, renamed code and duplicated behavior. These
structural checks cannot prove semantic reduction.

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

For the [native audit witness](scripts-refactor.md#registered-native-audit),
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
the checkout. Ruff checks the Deploy rule set on `src/` and rejects blanket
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

## Manual stages

After bootstrap, run these commands from a Git checkout:

```sh
uv run --locked --offline --no-sync python -m harness stage edit
uv run --locked --offline --no-sync python -m harness stage commit
```

`edit` runs Ruff lint and checks the executable inventory. `commit` also
validates the manifest and documentation and runs the Markdown and repository
policy unit suites. The stages use the active locked environment and inspect
tracked and unignored working-tree files, including uncommitted additions.
Use `make verify` for the full offline suite and its native tool checks.

See the [offline secrets scanner qualification](secrets-qualification.md)
for evidence on the advisory commit-stage candidate.

Use the [local advisory model pilot](model-review-qualification.md) to
replay its pinned synthetic evaluation on demand.

## Opt-in local hooks

After `make bootstrap`, make the pinned `uv` executable available on the
hook process's `PATH`. Add the command to your existing local setup for this
checkout. Both adapters run the corresponding offline stage and return its
exit status.

- **Edit.** Add the absolute path to
  [`harness/hooks/edit`](../../harness/hooks/edit) as an after-edit command in
  your editor or agent. Call the adapter in the checkout even if the editor
  starts it in another directory.
- **Commit.** Add [`./harness/hooks/commit`](../../harness/hooks/commit) as an
  additional pre-commit command in your existing Git hook manager for this
  repository. Run it from the worktree root and configure the manager to
  reject the commit on a nonzero status. Keep the other registrations.

For a standalone shell hook specific to this repository, use
`git rev-parse --path-format=absolute --git-path hooks/pre-commit` from the
worktree root to find its path. If you already have a shell hook, add this
block after the existing checks succeed and before any final success exit:

```sh
if [ -f ./harness/hooks/commit ]; then
    ./harness/hooks/commit || exit "$?"
fi
```

The file check keeps the hook usable on older revisions without the adapter.
If the hook delegates to a manager with `exec`, add the command in the manager
instead. If `git config --get core.hooksPath` reports no setting and the
resolved pre-commit path has no file or symlink, you can create a shell hook
there. Put `#!/bin/sh` on the first line, add the block above, and make the
file executable with `chmod +x`.

Git shares its default hooks directory across linked worktrees of the same
repository. Use a worktree-specific manager registration to opt in only one
worktree. If your configured `core.hooksPath` is shared across repositories,
use a repository-specific manager registration.

To remove the integration, delete just the added entry in your editor or
manager, or the added command or block in your shell hook. If you created a
standalone hook file for the adapter and it still serves only that adapter,
remove that file. Both [manual stages](#manual-stages) still work. If a hook
fails, rerun the corresponding manual command and check that the hook has
the same `uv` on its `PATH` as your terminal.

## PR quality verification

The `validate` job sets up the locked Python environment, installs Helm
v4.1.4 and runs `make doctor`. It passes the pull request base SHA to
`uv run --locked --offline python -m harness check pr-quality`. This runs
`make verify`, including the blocking `script-sprawl` comparison, from the
checkout root. The [package coverage gate](provider-coverage-qualification.md#offline-package-gate) runs through `make test`. The harness forwards output and preserves Make's exit status. The check
reports a missing Make executable or a 20-minute timeout as incomplete.
This deadline covers the entire command, including both coverage runs and
the editable and wheel installation checks. Individual tool limits still apply.
If Make fails and Helm is absent from `PATH`, the harness reports incomplete
Helm evidence alongside the native diagnostics. SIGTERM stops the Make process
group and exits with status 143.

Inspect [unit timing and independence](provider-coverage-qualification.md#unit-timing-and-independence)
for the advisory reference, local history and opt-in reproduction steps.
Preserve the failing output and run ID before trying another order.

The workflow then uses [hosted fixture staging](#hosted-fixture-staging) to
prepare the OpenTofu provider mirror and Argo CD render inputs in private
scratch directories. It runs `make iac-pilot-check`, `make kind-baseline-check`,
`make kind-recovery-qualification-check`, and `make kind-baseline-argo-check` with those inputs. Use the fixture
prerequisites in the verification tiers above for an offline replay.

To restore the prior invocation, change the PR quality step in
[`.github/workflows/validate.yml`](../../.github/workflows/validate.yml) to
`run: make verify` and restore the corresponding
[inventory entry](../../harness/README.md#repair-script-sprawl-violations).
Replay `make verify` and the dedicated Make targets with the same staged inputs.

## Hosted verification time budgets

The hosted margins are **production-optional**. On a laptop, stage the
prerequisites and use the same local harness checks. Only the Make watchdog
applies locally. No runner environment or hosted credentials are required.

| Check | Staging caps combined | Make watchdog | Job limit |
| --- | ---: | ---: | ---: |
| `kind-plan` | 13 min | 300 s | 21 min |
| `supply-chain` | 5 min | 600 s | 18 min |
| `workflows-asset` | 12 min | 600 s | 25 min |

Each job allows another minute for runner overhead, one for cancellation
and child cleanup, and one for publishing diagnostics to the log. These
are reserves, not sleeps. The staging total is the sum of step limits.
A staging timeout fails that step before Make starts. The final step uses
`exec` so signals reach Python. An explicit check step limit must cover
the watchdog and both cleanup and publication. A runner outage or forced
cancellation can still interrupt log delivery.

Run `REFACTOR_BASE=origin/main python -m harness check script-sprawl`
in the locked environment after changing a limit. The inventory compares
workflow budgets with the [local watchdogs](../../harness/manifest.py).
Preserve the check name, failing step and bounded log before replay.
On timeout the harness kills the Make process group and reports incomplete
evidence with exit 2 and a repair link. SIGTERM forwards partial streams
and exits 143. Each stream retains up to 64 KiB with a truncation marker.

To roll back to direct Make for any of these jobs, first revert the matching
budget guard and workflow wiring together. Then restore the historical
command and inventory fingerprint described below. Direct Make alone
does not provide the harness watchdog or its diagnostic handling.

## Hosted fixture staging

From the checkout root, run `python3 -m harness hosted-stage FIXTURE DESTINATION`
to fetch a reviewed Linux AMD64 artifact over HTTPS. Supply an existing private
directory owned by the current user. The command limits download size and time
for each artifact and verifies the pinned input before publishing it. Use curl
8.4.0 or later to limit response sizes even when a server omits the length.
A failed download preserves curl's exit status. An unavailable tool reports
incomplete with exit status 127. Create a fresh scratch directory before
retrying setup.

| Fixture | Files and prerequisites |
|:--|:--|
| `just` | Just 1.59.0 from the reviewed archive. Uses curl, the checked-in checksum, GNU sha256sum, and tar. Runs `just --version` after extraction. |
| `kind` | kind v0.31.0 as a private executable. |
| `kubectl` | kubectl v1.35.0 as a private executable. The rehearsal sets `--download-timeout 60` within its setup budget. |
| `kind-provider` | Read-only packed kind provider 0.0.4 in `mirror/` and a filesystem-only `opentofu.tfrc`. |
| `baseline-argocd` | Verified upstream `install.yaml` from the commit pinned by the baseline overlay. A digest mismatch fails staging before the native render check. |

The validate and rehearsal jobs both use the
[OpenTofu setup action](../../.github/actions/setup-pinned-opentofu/action.yml)
with its reviewed action SHA, OpenTofu 1.13.10, and installer checksum.
The validation workflow runs `python3 -m harness hosted-check kind-tofu "$RUNNER_TEMP"`
and `python3 -m harness hosted-check baseline-argocd "$RUNNER_TEMP"` to stage the
inputs and invoke the native checks. The substrate check uses distinct module
data directories, a disabled backend, an isolated kubeconfig and an unused
Docker socket. The baseline overlay gate independently verifies the staged
manifest digest and renders locally. The live rehearsal directly uses the
staging command and retains its own backend, module data, kubeconfig, target
checks and cleanup.

For local offline verification, provide the staged inputs explicitly and run
the native commands in the verification tiers. The standard PR validation
suite exercises the shared staging command offline with a local substitute
for curl. Use the original path filters or manual dispatch to run the
dedicated workflows with the pinned upstream inputs.

For rollback, restore the original setup steps from revision `1cafb95` in
[validate.yml](../../.github/workflows/validate.yml),
[kind-plan.yml](../../.github/workflows/kind-plan.yml) and
[kind-rehearsal.yml](../../.github/workflows/kind-rehearsal.yml) with the
matching entries in [the harness inventory](../../harness/manifest.toml).
Replay the restored preparation with the same verified fixtures and the native
offline gates. Rehearsal setup can be replayed through scratch backend
initialization on a disposable runner before any cluster operation.

## Supply chain verification

The `supply-chain` job uses Python from `.python-version` and uv 0.12.5.
`python -m harness check supply-chain` runs `make supply-chain` from the
checkout root. Make checks the lock and the [hashed export](dependency-policy.md#locked-python-audit)
before `uv audit --locked`. A failed export or pip-audit preflight stops
the scan. A cold runner may need registry access for the audit group. The harness forwards native diagnostics and
preserves Make's exit status. If Make fails and uv is absent from `PATH`, the
harness reports incomplete uv evidence alongside the native diagnostics. An
OSV cache miss in offline mode, a failed OSV request, an OSV HTTP error, or an
unreadable OSV response reports `incomplete` with the audit diagnostic. Lock
mismatches and vulnerability findings retain their native failures.

To replay the native gate, run `make supply-chain` from the checkout root with
the same uv version and advisory access. After the [budget rollback](#hosted-verification-time-budgets),
set `run: make supply-chain` in the `supply-chain` job in
[`.github/workflows/validate.yml`](../../.github/workflows/validate.yml) and
restore its [inventory entry](../../harness/README.md#repair-script-sprawl-violations).

## Scheduled drift

The [Deterministic drift workflow](../../.github/workflows/drift.yml) runs
daily at 22:17 UTC on the default branch. Use **Actions → Deterministic
drift → Run workflow** to replay it on demand. A PR changing the workflow
file also runs the same hosted stage so maintainers can verify its wiring.

The stage runs the existing Markdown links, repository policy, and Python
supply-chain checks. Read each check's diagnostics in the run log.

- Status 0 means all three checks passed.
- Status 1 means a check completed and reported a problem. Repair the
  reported file or lock, or review the advisory and resolve the affected
  dependency.
- Status 2 means some evidence is incomplete. Check the prerequisite or
  advisory-service diagnostic and rerun. The stage still reports other
  results, including documentation findings.

After `make bootstrap`, replay from a checkout with Python 3.12.14, Make, and
uv 0.12.5 using `uv run --locked --offline python -m harness stage drift`. The
audit queries OSV when advisory data is missing from the local cache. A checkout
or tool-install failure appears in the hosted setup step before the stage starts.

To roll back the trigger, disable **Deterministic drift** in Actions or
remove its schedule and dispatch through a PR. The individual
`python -m harness check supply-chain`, `make docs-check`, and existing
PR jobs are still available.

## Release asset verification

The `workflows-asset` job stages the locked Python environment with uv 0.12.5
and Helm v4.1.4. The hosted step runs `exec python -m harness check
workflows-asset` to replace its shell so cancellation signals reach the
harness. The harness invokes the existing `make workflows-asset-check`
target, which checks pinned delegated Argo, networking, and database assets
before checking the official namespaced Argo Workflows manifest. The native
checks verify SHA-256 digests, resource inventories, and the existing render
and namespace authority assertions.

The Make recipes use `uv run --locked --offline --no-sync` for the locked Python
environment. The native asset checks fetch the reviewed upstream releases
over HTTPS and perform their renders locally without cluster access. The
harness forwards native diagnostics and preserves Make's exit status. If Make
fails with uv or Helm absent from `PATH`, the harness reports the missing tool
as incomplete evidence. Missing or invalid release bytes and failed renders
fail the job.

The four capability paths use the same Python standard-library transport in
the installable provider package. The legacy commands forward through the
reviewed checkout's private source namespace. Registered runtime staging
verifies the package sources against the selected Git tree, and the
minimal-demo source digest includes the asset modules, namespace files and
the packaged [kind storage reference](dependency-policy.md#kind-storage-reference).
The database check verifies that reference locally before retrieving CNPG,
Barman and cert-manager. The package check exercises the offline reference
in both installs and refuses changed or absent data in a staged checkout
even with a valid wheel installed.
The database and networking workers keep their command names, input/output
formats and caller-owned deadlines. They reuse the existing process-group
cleanup through the compatibility entry points.

Keep `scripts.network_assets` and `scripts.database_assets` until #282 and
#283 replace their launchers and the private-file and JSON exchanges.
Retire the delegated Argo configuration alias with its callers in #284 and
the Workflows command adapter after #280 and #271 provide installed routes.
Check for remaining callers and reviewed pins before deletion in #305.
The [shared runtime](#shared-kubernetes-and-command-operations) forwards
asset errors to the asset classifier. General source staging belongs to #266.

Capability release files still select exact upstream URLs and SHA-256 digests.
The transport permits one HTTPS redirect from GitHub to its approved
release-asset hosts. It streams up to 32 MiB for networking assets and 16 MiB
per asset elsewhere. The parent checks the length and SHA-256 of the bytes
received from the worker before parsing, so extra stdout fails verification.
The isolated wheel check exercises successful and mismatched pins for all
four paths using local fixtures.
At most four transfers run per request, each in a supervised subprocess.
The default wall-clock limits are 60 seconds per transfer and 180 seconds
per batch. Argo Workflows uses 120 seconds for its single manifest.
Existing caller deadlines can stop the networking and database workers
earlier, including their outstanding transfers. Networking worker output
still uses the caller's private temporary directory.

The transfer process uses fixed exit codes. Supervised launchers send one
`asset-v1:<reason>` line on stderr and keep stdout and chart files for data.
Standalone launchers still print human diagnostics. Older launchers can
report an exact known diagnostic. Extra or unknown output yields only a
generic dependency failure and exit code.

Check `failure.assetFailure` in the CLI result or private qualification
receipt. For `network` or `timeout`, check connectivity and the caller's
deadline. Both worker and supervisor timeouts retain `timedOut`. For `size`
or `digest`, compare the bytes with the reviewed limit and SHA-256. For
`verifier`, check the locked TLS extra. For `signature`, check publisher
evidence. For `document`, `database_document` or `inventory`, inspect the
reviewed manifest format or resource set. Never bypass verification.
Receipts omit commands, URLs, payloads and process output.

Preview, configuration validation and `make verify` use local
checks and fixtures and never fetch these assets.

The transport adds no binary or Python package prerequisite. Python's
blocking socket timeout requires subprocess supervision to enforce a
wall-clock budget. curl supplies a transfer deadline, but would add a
runtime binary and still need redirect-host and SHA-256 policy. Its
streaming cap for responses without a length requires curl 8.4.0 or newer.
vendir can verify pinned HTTP checksums, but would add a binary and another
staging configuration while leaving the redirect and transfer limits to the
caller. [Python HTTP client](https://docs.python.org/3.12/library/urllib.request.html)
· [curl options](https://curl.se/docs/manpage.html#--max-filesize)
· [vendir HTTP specification](https://carvel.dev/vendir/docs/v0.47.x/vendir-spec/)

Run `make workflows-asset-check` from the checkout root to replay the native
gate with the same reviewed pins and tool versions. After the [budget rollback](#hosted-verification-time-budgets), restore
`run: make workflows-asset-check` in the `workflows-asset` job in
[`.github/workflows/validate.yml`](../../.github/workflows/validate.yml) and
restore its [inventory entry](../../harness/README.md#repair-script-sprawl-violations).
Keep the prior job tool and release pins when replaying the gate.

## Provider independence

The dedicated CI job stages the locked Python environment and Helm v4.1.4,
then archives `HEAD`. Every committed file under `scripts/`, `src/` and `tests/`
must match its Git blob, including nested qualification data. The check scans Python import statements and
literal calls to `importlib.import_module` and `__import__`, including import
aliases. The manifest's compatibility adapters can import the harness.
Provider modules and tests must be independent of those adapters and the harness.
Computed module names and other loaders rely on native runtime coverage.

The check runs the provider digest command and
`python -m scripts.configuration_check` before and after removing `harness/`
from the temporary archive. Both layouts must return the same `sha256:`
digest and the same nonempty configuration summary. Native unittest discovery runs from the stripped archive.
The native subprocess environment passes through the executable search path,
locale, and documented fixture inputs, and uses an isolated home and offline
Docker and Kubernetes settings.

For a local run that includes the optional dedicated suites, stage Just and the
[registered-kind Git-history fixtures](registered-kind-lifecycle.md#run-the-offline-gate),
and the pinned Argo CD overlay inputs listed above. For Just tests that fetch
local Git objects or read legacy source, set `KIND_TEST_PRE_EXTRACTION_CHECKOUT`,
`KIND_TEST_QUALIFIED_CHECKOUT`, and `KIND_TEST_LEGACY_JUSTFILE`, because the
archive has no Git history. The existing dedicated CI jobs still stage their
pinned inputs. The [provider coverage qualification](provider-coverage-qualification.md)
describes the blocking package gate and the separate historical fixture baseline.

The [Perfeng pinned-source replay](provider-consumer-pin-qualification.md#automated-offline-gate)
runs in the integration lane of `make verify`. It requires the original Git
commit, the reviewed consumer fixture and the locked Python tools. It checks
source and preview compatibility without operating a cluster.

## Check contracts

The repository policy checker reports the affected path and rule. It validates
local Markdown destinations and anchors, required summaries, issue and pull
request templates, and ADR numbering and indexing. It does not prescribe a
GitHub Action reference style, resolve remote links, or infer infrastructure
health. Regression tests cover accepted and rejected states.

`harness.check_docs.shell_fences` returns the text and line range of each shell
fence for inventory callers. Pass a document role of example, archived, or
operation. A fence can override it with an info string such as `bash example`.

The setup-uv action intentionally retains its reviewed commit hash as the owner's
explicit exception to the general major-version action preference.

The metadata workflow checks repository policy at the exact trusted base SHA
and validates a visible closing issue link in human PR bodies. Titles and
branches follow the selected skill without a repository-specific syntax.
Dependabot is exempt from the issue link requirement.

To replay the job, check out its exact trusted base SHA and set
`GITHUB_EVENT_PATH` to a local event JSON file. Follow the setup steps at that
revision and run the `Validate pull request event` step of
[`.github/workflows/pr-metadata.yml`](../../.github/workflows/pr-metadata.yml)
at that SHA. The pre-migration workflow uses
`python -m scripts.repository_policy --pr-event`, and the migrated workflow uses
`python -m harness check repository-policy --pr-event`. The two commands can
format stderr differently.

If the base revision lacks the harness entry point or the job runs additional
checks, restore `python -m scripts.repository_policy --pr-event` in the workflow
and its matching inventory entry in `harness/manifest.toml`. Replay the same
event with the restored command. `make pr-event-check` also runs the legacy
command through the locked environment.

`make configuration-check` validates the Perfeng profile, all isolated
budgets and node images, Cilium values and pins, database releases, and
the coordinated Argo CD and Workflows selections. The installed
`k8s_infrastructure_provider.configuration.validate(root, node_image=pin)`
reads declarations from the supplied provider root and returns the summary.
Use the reviewed node image from the same revision's `scripts/local_kind.py`.
A disagreement raises `ValueError` before any success output. The check
does not fetch manifests, run external tools or contact a cluster.
Unit tests exercise identity, refusal, timeout, failure, and recovery behavior
with process boundaries replaced. A successful offline run is not evidence of
a successful live cutover.

Networking tests include real loopback SSL trust/hostname verification, without
a cluster or host trust-store change. Kubernetes exec failures cannot count as
policy denial. Actual packet enforcement and Gateway/TLS evidence require the
separately authorized [native network qualification](../networking-and-ingress.md).
Database tests cover explicit namespace opt-in, legacy delegation compatibility,
foreign-resource refusal, immutable assets, native denial positive controls and
UID-guarded destructive fixture operations. They do not simulate proof of real
storage or SQL persistence; those need the separately authorized
[database qualification](../database-and-storage.md#native-qualification-and-disposal).

## Extending the harness

Add a provider-specific offline format, validation, static/security, and
reviewed-plan check with the provider capability that requires it. Place it
under a named Make target, test the important rejection path, and wire it into
CI at the appropriate tier. Keep live plan, apply, and destroy operations
distinct, target-verified, and outside `make verify` and `make validate`.
Recurring review findings should become a focused checker or clearer guidance
when a deterministic local check can catch them early.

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
