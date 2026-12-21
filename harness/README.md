# Repository checks

## TL;DR

- Use `python -m harness list` and `explain` to find checks and prerequisites.
- Run checks from the checkout root. Bootstrap the locked environment before
  running the offline stages or full PR quality check.
- Use the check's native output and the remediation sections below to diagnose
  failures.

Run `make doctor` from the checkout root before bootstrap. It reports
independent failures together. Only a matching uv probes the selected
Python with downloads disabled. Fix PATH using the [local setup](../README.md#development)
and repeat the check. No command in this probe runs the project environment.

Run these commands from the checkout root. Discovery uses the Python standard
library. Run manifest lint, Markdown links, and repository policy in the locked
Python environment after `make bootstrap`.

```sh
python -m harness list
python -m harness explain repository-policy
uv run --locked --offline --no-sync python -m harness lint
uv run --locked --offline --no-sync python -m harness check markdown-links
uv run --locked --offline --no-sync python -m harness check repository-policy
GITHUB_EVENT_PATH=/absolute/path/to/event.json uv run --locked --offline --no-sync python -m harness check repository-policy --pr-event
python -m harness check supply-chain
uv run --locked --offline --no-sync python -m harness check pr-quality
python -m harness check workflows-asset
uv run --locked --offline --no-sync python -m harness check script-sprawl
uv run --locked --offline --no-sync python -m harness stage edit
uv run --locked --offline --no-sync python -m harness stage commit
```

Use `list` and `explain` to read check stages, prerequisites, guides, and
remediation. Run checks individually by ID. `check` validates the required
legacy adapter declarations before dispatch. `lint` validates those
declarations and verifies that the guide and remediation references resolve.

The [engineering harness guide](../docs/development/harness.md) describes the
full verification suite and its native prerequisites. `make test` runs the
provider and harness suites. Run `python -m unittest discover -s tests -v`
from the checkout root when verifying the provider alone, including in a
source archive with the harness removed.

The legacy `python -m scripts.check_docs` and
`python -m scripts.repository_policy` commands remain available in the locked
environment. Run `python /absolute/path/to/scripts/check_docs.py` to check the repository
containing the script from any working directory.

## Repair Markdown links

Use the path in the diagnostic to find the link. Repair its destination
relative to the document, or match its fragment to the destination heading.
Keep local destinations within the checkout. Rerun
`uv run --locked --offline --no-sync python -m harness check markdown-links`.

## Repair repository policy violations

Address the reported path and rule. Restore missing guidance, template
sections, or ADR index entries as needed. For an event failure, set
`GITHUB_EVENT_PATH` to the local GitHub event file and ensure the human pull
request body places a closing issue reference in visible prose. Rerun the
original check, including `--pr-event` when verifying PR metadata.

## Repair script-sprawl violations

When `origin/main` is missing, set `REFACTOR_BASE` to the reviewed local
base commit. An unavailable base returns status 2. Compare the same base
before and after the change.

For a declarative tree violation, follow the
[cluster migration table](../docs/development/engineering-standards.md#declarative-cluster-tree).
Remove host code from `clusters/`, replace links with reviewed regular data
and clear executable bits in both the working tree and the Git index.
Compare frozen paths with the PR base and inspect staged changes. Adding
an inventory entry cannot approve them. A new declarative format needs
focused acceptance and refusal fixtures in `harness/tests/test_cluster_tree.py`.

For legacy Python growth, follow the [migration rules](../docs/development/engineering-standards.md#python-migration).
Move remaining behavior into the appropriate package and remove its previous
implementation. Adding a manifest entry cannot approve implementation growth.
Use the [base comparison](../docs/development/harness.md#verify-a-python-migration)
to confirm the result against the same reviewed revision.

Use the reported path and entry name to review the executable surface. Register
each approved entry individually in `harness/manifest.toml`. Python commands
using `__main__.py`, a `__main__` guard, a Python shebang, or a top-level dispatch
such as `raise SystemExit(main())` go in `inventory.python`. Also use
`inventory.executable` for files with executable mode in the index or working
tree. Register named Make rules and Just recipes and aliases by file and name.
The two legacy Python adapters are already registered in `compatibility`.
Review [the operator inventory](../docs/development/scripts-refactor.md#operator-inventory)
before changing a route. Register the target of an alias as `alias TARGET`.
Keep canonical module names in `inventory.routes` and sourced shell libraries
in `inventory.shell`. Review the actual shell fences or launcher generator
diff before copying the reported SHA-256 into `inventory.runbook` or
`inventory.generated`. Never execute Markdown to regenerate the inventory.

Register each workflow step by file, job, and step ID or name. For an unnamed
step the inventory uses the action name or first command line. Register local
composite action steps by their action file and the `composite` job name.
Register a new verification step as `harness` and use a single
`python -m harness` invocation.
Direct `python3 -m harness` invocations also qualify. A step can use `exec`
with direct Python so cancellation signals reach the harness.
Exact legacy verification steps retain their approved fingerprints until their
hosted migration. The [PR metadata rollback](../docs/development/harness.md#check-contracts)
allows restoring `python -m scripts.repository_policy --pr-event` in the
`Validate pull request event` step together with its original inventory entry
and exact approved fingerprint
`53ca35903ca04e8ace236a2419435961a61f70b9d3dc97f98fe550b4e14a1223`.
The [PR quality rollback](../docs/development/harness.md#pr-quality-verification)
restores the `validate / make verify` inventory entry with kind `harness`,
command `make verify`, and fingerprint
`2a7130c7dd7ad99e597cf03f636a2d24fcd13e0dc740136cb8699e4530c49b95`.
For the three bounded jobs below, follow the
[hosted budget rollback](../docs/development/harness.md#hosted-verification-time-budgets)
before restoring a direct Make step. When fixing a timeout finding, check
each staging limit and the final check step before changing the job limit.
Keep the local watchdog independent of hosted setup.
The [registered kind rollback](../docs/development/registered-kind-lifecycle.md#run-the-offline-gate)
keeps the `offline-plan / Exercise registered lifecycle and reviewed legacy
fixtures without cluster access` entry with kind `harness`, restores command
`make kind-plan-check`, and restores fingerprint
`b1956bbc429ddcf371c76fa709d7b3b734b1349d357ffd9c5ff7750de6e27911`.
The [supply-chain rollback](../docs/development/harness.md#supply-chain-verification)
restores the `supply-chain / make supply-chain` entry with kind `harness`,
command `make supply-chain`, and fingerprint
`643dba5c31712f1ce4a70fa1a1785625420f9989b8cc963d0c39b6ffc65051f6`.
The [release asset rollback](../docs/development/harness.md#release-asset-verification)
restores the `workflows-asset / make workflows-asset-check` entry with kind
`harness`, command `make workflows-asset-check`, and fingerprint
`7934d6221d0925f0868942c1a8a0d685c59c3cfb05e8162499c6d4f4b1ea0d82`.
For an approved workflow change, review the step and update its `command` and
`sha256` using the first command line in the workflow and the fingerprint
reported by the check.
The fingerprint binds the command or action and its step inputs, including
multiline shell.
The hosted kind rehearsal steps are registered individually as operational.

## Repair manual stage failures

Follow the named check's remediation and native output. Ruff and unittest
preserve their native exit statuses. A stage returns the highest status among
its blocking checks. An `incomplete` diagnostic means required evidence was
unavailable or timed out and contributes status `2`. Use `make bootstrap` to
stage the locked Python environment and rerun the stage with Git available.
Once bootstrapped, the stages run without downloading tools or reaching a cluster.

## Repair PR quality failures

Stage Make, the locked Python environment, kubectl v1.35.0 and Helm v4.1.4. Address the native
diagnostic and rerun `make verify` from the checkout root to reproduce the
failure. To reproduce the 20-minute deadline for the full check, run
`uv run --locked --offline python -m harness check pr-quality`. If Make cannot
start or the deadline expires, the harness reports the check as incomplete.
If Make fails and Helm is absent from `PATH`,
the harness also reports incomplete Helm evidence and preserves Make's native
diagnostics and status. Native output above 512 KiB per stream is marked as
truncated. Use the
[PR quality guide](../docs/development/harness.md#pr-quality-verification)
to replay the dedicated OpenTofu and Argo CD render checks with their staged
inputs.

## Repair supply chain failures

Stage Make and uv 0.12.5 and run `make supply-chain` to reproduce the native
diagnostics. For a failed [export preflight](../docs/development/dependency-policy.md#locked-python-audit),
check the lock and audit tools before retrying. Never drop hash checks.
If uv cannot obtain or read the required OSV data, inspect the
native diagnostic and rerun the check when advisory data is available. A
missing Make executable or a ten-minute timeout also reports incomplete
evidence. If Make fails and uv is absent from `PATH`, the harness reports
incomplete uv evidence alongside the native diagnostics. Native output above
64 KiB per stream is marked as truncated. On SIGTERM, the harness stops the
Make process group, forwards partial native output, and exits with status 143.

## Repair release asset failures

Stage Make, uv 0.12.5, the locked Python dependencies, kubectl v1.35.0 and Helm v4.1.4.
Run `make workflows-asset-check` to reproduce the native download, integrity,
inventory, or render failure. Restore access to the reviewed release assets
when a download fails. A missing Make executable or a ten-minute timeout
reports incomplete evidence. If Make fails with uv or Helm absent from
`PATH`, the harness reports the missing tool alongside Make's native
diagnostics and preserves its exit status. On SIGTERM, the harness stops the
Make process group, forwards partial native output, and exits with status 143.

## Repair provider independence failures

Run the provider-independence check from a Git checkout with the locked Python
dependencies, kubectl v1.35.0 and Helm v4.1.4 staged. It checks the committed source archive, so
commit the changes you intend to verify first. Keep all committed provider and
test Python files in the archive, and move imports of the harness and its
compatibility adapters out of provider operations and provider tests. Use the
reported digest and unittest diagnostics to reproduce archive failures. See the
[provider independence guide](../docs/development/harness.md#provider-independence)
for the optional dedicated test fixtures.

## Repair registered kind plan failures

Stage the pinned Just binary and reviewed fixture revisions described in the
[registered kind walkthrough](../docs/development/registered-kind-lifecycle.md#run-the-offline-gate).
Use `make kind-plan-check` from the checkout root to reproduce the native
failure. The harness forwards native output and preserves Make's status.
A missing Make executable, unset or empty `KIND_TEST_JUST`, or a 300-second
command timeout reports incomplete evidence. Native output above 64 KiB per
stream is marked as truncated. On SIGTERM, the harness stops the Make process
group, forwards partial native output, and exits with status 143.

See the [harness changelog](CHANGELOG.md) for changes to guides and checks.
