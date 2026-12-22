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

## Find the right guide

| Task | Guide |
| --- | --- |
| Choose a check or repair a failure | [Verification tiers](#verification-tiers) and [check-specific repairs](../../harness/README.md) |
| Write or replay tests | [Testing](testing.md), [optional mutation](mutation-testing.md) and [registered lifecycle](registered-kind-lifecycle.md) |
| Change a provider | [Capability APIs](capability-api.md), [compatibility inventory](scripts-refactor.md) and [migration checks](testing.md#verify-a-python-migration) |
| Investigate CI | [Timeouts, fixture staging, drift and rollback](ci-recovery.md) |
| Check release trust | [Publisher verification](dependency-policy.md#addon-publisher-verification) and [incident response](dependency-policy.md#supply-chain-response) |
| Interpret measurements | [Evaluation index](../evaluations/README.md) |

## Local prerequisites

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

## Current guide checks

Repository policy compares setup actions, hosted downloads and current guide
versions with the same inputs used to select tools. Python comes from
`.python-version`. The uv requirement and `tool.harness.renderers` in
`pyproject.toml` drive doctor. The minimal-demo profile owns the kind CLI.
Under `clusters/local-kind/iac-pilot/`, the Just checksum filename,
`main.tf` and `.terraform.lock.hcl` own Just, OpenTofu and the kind provider
respectively. Repair the consumer at the reported location. Change an owner
only during an intentional upgrade.

Prefer a descriptive link to the test file. For precise examples, policy
checks filenames and globs, dotted test modules, pytest node IDs (including
parameter IDs), single-line keyword expressions and the registered
lifecycle guide’s bare test methods. Run `pytest --collect-only -q` in the
locked environment to find current names. Collection imports checkout tests
with sockets disabled. It runs neither test bodies nor guide commands.
Archived shell examples and records under `docs/evaluations/`,
`docs/decisions/` and `docs/migrations/` keep their original versions.

## Verification tiers

| Tier | Command | Evidence and prerequisites |
|:--|:--|:--|
| Toolchain | `make doctor` | Check Git, GNU Make, uv 0.12.5, Python 3.12, Helm v4.1.4 and kubectl v1.35.0 with Kustomize v5.7.1 offline. |
| Setup | `make bootstrap` | Resolve `uv.lock` with the pinned uv. Network may be needed. |
| Inner loop | `make verify` | Runs repository, unit, integration, coverage, package, configuration and metrics checks offline. See [testing](testing.md). |
| PR quality | `uv run --locked --offline python -m harness check pr-quality` | Runs the full `make verify` target in the PR validation job. Requires Make, the locked environment, kubectl v1.35.0 and Helm v4.1.4. |
| Kind substrate | `make kind-baseline-check`, `make kind-recovery-qualification-check` and `make iac-pilot-check` | OpenTofu formatting, validation and plan-only tests with the [locked provider staged offline](../kind-iac-rehearsal.md#setup). Runs in the PR validation job. |
| Kind baseline Argo CD overlay | `make kind-baseline-argo-check` | Runs in PR validation. Set `KIND_BASELINE_KUBECTL` to the pinned kubectl v1.35.0 binary and `KIND_BASELINE_ARGO_INSTALL` to the staged upstream `install.yaml` at the overlay's pinned commit. The check verifies the manifest digest, renders locally, and checks ownership, seven controllers, and the Redis image and pull policy. |
| Registered kind lifecycle | `python3 -m harness check kind-plan` | Runs `make kind-plan-check` in the dedicated offline hosted job. See the [registered kind walkthrough](registered-kind-lifecycle.md#run-the-offline-gate) for the pinned Just binary and reviewed fixtures. |
| Provider independence | `uv run --locked --offline python -m harness check provider-independence` | Compare provider source digests and run native tests from an archive without `harness/`. Requires a Git checkout, the locked Python environment, kubectl v1.35.0 and Helm v4.1.4. |
| PR metadata | `uv run --locked --offline python -m harness check repository-policy --pr-event` | Run the hosted check against `GITHUB_EVENT_PATH` using the trusted base checkout and its locked Python environment. |
| Supply chain | `python -m harness check supply-chain` | Runs `make supply-chain` in the dedicated hosted job. Requires Make, pinned uv, and current advisory data, which may need network access. |
| Scheduled drift | `uv run --locked --offline python -m harness stage drift` | Repeats documentation and supply-chain checks with distinct findings and incomplete outcomes. See [scheduled drift](ci-recovery.md#scheduled-drift). |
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
with unmodified production parsers and checks exact spelling on separate
copies. It compares registered examples with launcher help. Only fixed test
inputs reach dispatch. Never execute commands extracted from Markdown.
The [operator argument tests](../../tests/test_operator_arguments.py) run
the real modules with temporary state and no provider tools. Keep examples as simple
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
is opt-in. See the [mutation procedure](mutation-testing.md).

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
keep their original launcher. Follow the [adapter retirement conditions](engineering-standards.md#declarative-cluster-tree).

For a new provider revision, generate a fresh digest and admission request.
Keep the original checkout, selection, private state and receipts for
recovery. Never edit a receipt to adopt a different revision. Follow the
[pinned replay](provider-consumer-pin-qualification.md) before proposing a pin.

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

For a hosted failure, check [staging and time budgets](ci-recovery.md) before
[restoring a workflow step](ci-recovery.md#restore-a-workflow-step).

The `validate` job sets up the locked Python environment, installs Helm
v4.1.4 and runs `make doctor`. It passes the pull request base SHA to
`uv run --locked --offline python -m harness check pr-quality`. This runs
`make verify`, including the blocking `script-sprawl` comparison, from the
checkout root. The [package coverage gate](testing.md#offline-package-gate) runs through `make test`. The harness forwards output and preserves Make's exit status. The check
reports a missing Make executable or a 20-minute timeout as incomplete.
This deadline covers the entire command, including both coverage runs and
the editable and wheel installation checks. Individual tool limits still apply.
If Make fails and Helm is absent from `PATH`, the harness reports incomplete
Helm evidence alongside the native diagnostics. SIGTERM stops the Make process
group and exits with status 143.

Inspect [unit timing and independence](testing.md#unit-timing-and-independence)
for the advisory reference, local history and opt-in reproduction steps.
Preserve the failing output and run ID before trying another order.

The workflow then uses [hosted fixture staging](ci-recovery.md#hosted-fixture-staging) to
prepare the OpenTofu provider mirror and Argo CD render inputs in private
scratch directories. It runs `make iac-pilot-check`, `make kind-baseline-check`,
`make kind-recovery-qualification-check`, and `make kind-baseline-argo-check` with those inputs. Use the fixture
prerequisites in the [verification tiers](#verification-tiers) for an offline replay.

## Supply chain verification

The `supply-chain` job uses Python from `.python-version` and uv 0.12.5.
`python -m harness check supply-chain` runs `make supply-chain` from the
checkout root. Make checks the lock and the [hashed export](dependency-policy.md#locked-python-audit)
before `uv audit --locked`. The internal `python -m harness check-export`
command reads generated requirements on standard input and compares all
releases and artifact hashes with `uv.lock`. Failed or empty exports and
comparison failures stop the scan. A cold runner may need registry access
for the audit group. The harness forwards native diagnostics and
preserves Make's exit status. If Make fails and uv is absent from `PATH`, the
harness reports incomplete uv evidence alongside the native diagnostics. An
OSV cache miss in offline mode, a failed OSV request, an OSV HTTP error, or an
unreadable OSV response reports `incomplete` with the audit diagnostic. Lock
mismatches and vulnerability findings retain their native failures.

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

For worker errors inspect the [asset failure contract](capability-api.md#asset-transport-and-failures).
See the [transport comparison](../evaluations/dependencies.md#release-transport) for tool limits.
Use the [publisher key procedure](dependency-policy.md#review-or-rotate-a-release-key)
for a pin change. Preserve the original evidence before replay.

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
and the pinned Argo CD overlay inputs in the verification tiers. For Just tests that fetch
local Git objects or read legacy source, set `KIND_TEST_PRE_EXTRACTION_CHECKOUT`,
`KIND_TEST_QUALIFIED_CHECKOUT`, and `KIND_TEST_LEGACY_JUSTFILE`, because the
archive has no Git history. The existing dedicated CI jobs still stage their
pinned inputs. See the [blocking package gate](testing.md#offline-package-gate) and
[historical fixture baseline](../evaluations/coverage.md).

The [Perfeng pinned-source replay](provider-consumer-pin-qualification.md#automated-offline-gate)
runs in the integration lane of `make verify`. It requires the original Git
commit, the reviewed consumer fixture and the locked Python tools. It checks
source and preview compatibility without operating a cluster.

## Check contracts

The repository policy checker reports the affected path and rule. It validates
local Markdown destinations and anchors, required summaries, issue and pull
request templates, and ADR numbering and indexing. It does not resolve remote links or infer infrastructure health. Regression tests cover accepted and rejected states.

`harness.check_docs.shell_fences` returns the text and line range of each shell
fence for inventory callers. Pass a document role of example, archived, or
operation. A fence can override it with an info string such as `bash example`.

The offline `script-sprawl` check enforces [immutable action references](dependency-policy.md#review-an-action-update)
independently of the reviewed step fingerprints.

For event replay use the [trusted base procedure](ci-recovery.md#pr-metadata).
See the [configuration API](capability-api.md#configuration) for the
offline profile and release checks.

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
