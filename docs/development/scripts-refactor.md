# Python scripts refactor

## TL;DR

- For current work follow the [Python migration rules](engineering-standards.md#python-migration).
  The Q1–Q21 sequence below records the earlier checkout-based refactor.
- Use the [operator inventory](#operator-inventory) to compare commands,
  imported implementations, launchers, aliases and runbook procedures.
- Preserve pinned entry points and worker contracts until their caller
  audits and archive replays pass.
- The [combined qualification](#q21-verify-and-report-the-combined-layout)
  accounts for all 73 original top-level files. See [#173](https://github.com/stanimirivanov/k8s-infrastructure/issues/173)
  for that sequence and [#248](https://github.com/stanimirivanov/k8s-infrastructure/issues/248)
  for the active migration.

## Operator inventory

The #266 source migration removed the temporary `setup.py` mapping.
The current inventory has 41 registered entries. The historical comparison
below preserves the counts for the revisions it measured.

Use the current [script-sprawl check](../../harness/sprawl.py) and the
[registry](../../harness/manifest.toml) for new changes. Q1–Q21 below
describe earlier decisions. This local report compares the review at
`9edb5cd` with the merged transport at `df76700`. The inventory change
itself adds no operator route or shell fence.

| Measure | Review | After #312 |
|:--|--:|--:|
| Registered entry and orchestration files | 39 | 42 |
| Make targets including one compatibility alias | 25 | 26 |
| Just recipes / forwarding aliases | 10 / 7 | 11 / 7 |
| Sourced shell libraries | 5 | 5 |
| Command and worker adapters in the top level of `scripts/` | 25 | 25 |
| Import-only adapters there / distinct imported modules | 47 / 48 | 47 / 48 |
| Distinct implementation modules reached directly by all 72 adapters | 73 | 73 |
| Generated launcher sources | 1 | 1 |
| Active shell fences / lines inside them | 100 / 539 | 102 / 467 |
| Example / archived shell fences | 0 / 23 | 0 / 23 |

Count each existing path in the union of Python, compatibility, executable,
Make and Just registrations once. The original 30 Python entries, two
harness adapters, three executable files and four task files total 39.
The declaration validator, `setup.py` and the asset transfer worker bring
that to 42. CI and composite steps have their own fingerprint checks.
Do not add rows together. The 25 commands already occur in the file
count. The two harness adapters are among them. The 47 import-only
files expose 48 modules because `scripts/kubernetes.py` forwards to two.
Deduplicate direct implementation module names from `_implementation`,
`main` and explicit re-exports. This measures the first imported module,
not transitive code size. The Docker generator also implements the bounded
adapter. Its temporary file adds no tracked entry.

The registered-kind guide went from 13 fences and 102 lines to 14 and
27 as the qualification procedure became two invocations. The harness
guide added one fence and three lines. Count all lines inside each active
shell fence, including continuations and comments. The locked Markdown
parser handles indentation. Untagged shell procedures default to active.
The [legacy pilot](../local-kind-opentofu.md), [coverage replay](provider-coverage-qualification.md)
and [mutation replay](mutation-testing-qualification.md) target historical
revisions and default to archived. Use `sh operation` to override that
default, `sh archived` for another historical replay and `sh example`
only for inert illustrations. Review active and archived blocks in order,
including language and role. Prose edits leave their digest unchanged.

### Reproduce the local report

After `make bootstrap`, run
`REFACTOR_BASE=origin/main uv run --locked --offline --no-sync python -m harness check script-sprawl`
at the checkout root. It includes unignored local files. For a committed
snapshot use `git archive --format=tar 9edb5cd | tar -xf - -C "$snapshot"`
with an empty private scratch directory. From the current checkout run
`uv run --locked --offline --no-sync python -c 'from pathlib import Path; from harness.sprawl import archive_summary; import sys; print(archive_summary(Path(sys.argv[1])))' "$snapshot"`.
Repeat with `df76700` or `HEAD` in another empty directory. This uses
each archive's registrations and the same current scanner. It reads
archived sources as data. The report contains counts only.

### Retained families and exit checks

| Owner and family | Caller and standard alternative | Reason to retain and migration check |
|:--|:--|:--|
| Harness, Make and hooks | Contributors and CI use Make, uv and native Git hooks | Keep locked offline dispatch and the `docs` alias until stage tests and caller search prove parity. Check `harness.tests.test_stages`. |
| Packaging and engineering workers | Build backend, CI and unittest use setuptools, JSON Schema and native test discovery | Keep package discovery, reviewed declarations and historical test entry points until wheel, declaration and discovery fixtures cover their replacements. |
| Registered kind, Just and shell libraries | Operators use Just, Bash, OpenTofu and kubectl | Preserve operator behavior and pinned replay. The [declarative cluster rule](engineering-standards.md#declarative-cluster-tree) freezes the six remaining files for retirement. Create, verification and encrypted teardown use the registered package. Retire the three remaining libraries through #325–#326, move dispatch out in #326 and remove the exceptions in #327. Replay `make kind-plan-check`. |
| Provider lifecycle, capacity, recovery and metrics | Consumer archives and operators use kind, Docker, Helm and kubectl | Preserve selected profile, local limits, private state and recovery receipts. Require the [archive replay](provider-consumer-pin-qualification.md) and existing profile fixtures before switching callers. |
| Capability and qualification commands | Network, database, Argo and storage callers use Helm, Kustomize, Kubernetes Jobs and the packaged asset API | Keep release selection, deadlines, UID checks and failure evidence. Require installed and staged success and refusal tests in [the migration gate](harness.md#verify-a-python-migration). |
| Import forwarding | Consumers and historical tests can import canonical modules directly | Retain shared module state and documented imports until the [caller audit](#import-only-compatibility-inventory) and archive replay permit retirement under #305. |
| Historical OpenTofu pilot | The [rehearsal](../kind-iac-rehearsal.md) uses `scripts.iac_pilot` with native `tofu show -json`, kind and kubectl. The three grouped adapters bind the selected checkout and preserve imports. | Keep these paths until the archived command, pending receipts and runtime/state imports have passed replacement replay and the #305 caller audit. The installed preview remains offline. |
| Perfeng kind discovery | `LocalKind.clusters()` guards native kind inventory with Docker context inspection. The metrics caller uses `verify_local_docker()` without inventory | Keep `scripts/local_kind.py` and the provider adapter for the Environment archive reader, metrics and bootstrap imports until all pins and imports migrate and pass replay (#305). |
| Minimal-demo Docker generator | kind discovers Docker through PATH. kind v0.31.0 has no stopped-node callback | The packaged [Docker adapter](../../src/k8s_infrastructure_provider/cold_start/_docker.py) generates the private launcher for minimal bootstrap. Retire interception only with [equivalent pre-start proof](../decisions/0016-bounded-kind-prestart.md). |
| Runbook authors | Operators and maintainers use native commands or existing harness checks | Retain local setup, explicit approvals and historical recovery instructions. Compare the same inputs and failure evidence before replacing a procedure. Keep archived pins replayable. |

The scanner reports one generator per non-test Python source containing
a literal shebang or executable chmod mode. Review its whole source digest.
Check computed commands, dynamically assembled scripts, unlabelled code
blocks and task bodies manually. The inventory never evaluates Markdown
or imports a scanned module. Follow the [repair instructions](../../harness/README.md#repair-script-sprawl-violations)
when a registration changes.

### Minimal-demo cold start compatibility

[Cold start](../../src/k8s_infrastructure_provider/cold_start/__init__.py)
binds one selected profile to preparation, admission and the capped worker.
`Command` keeps the six `scripts.minimal_bootstrap` actions. The operator
steps in [cold preparation](../minimal-preparation.md) stay the same.
Git supplies the reviewed archive, the shared source inventory binds nested
files, and the isolated profile calculates scheduler envelopes. Bootstrap
receipts reuse the Docker journal writer, including directory sync.

The four adapters under `scripts/providers/local_kind/minimal_demo/` remain
for the following callers.

- `bootstrap.py` binds the checkout lifecycle and the deferred image staging
  operation. Packaged peak measurements and network continuation (#288)
  still read the cold receipt and verify the original node lifetimes.
- `preparation.py` supplies private selection and store checks to the Argo
  cycle. Remove these aliases when its worker uses the package directly.
- `docker.py` connects `scripts.bounded_docker` to the reviewed profile.
  The generated worker uses the current interpreter in isolated mode and
  selects that archive before importing its command.
- `foundation.py` supplies profile rendering and the reviewed database helper
  image to the Docker worker and storage checks.

Retire the compatibility imports after the named callers and pinned archives
pass direct package replay (#305). The missing kind pre-start hook has its
own removal condition in [ADR 0016](../decisions/0016-bounded-kind-prestart.md).
A cold receipt never grants installed acceptance.

### Minimal-demo image staging

The [image staging package](../../src/k8s_infrastructure_provider/image_staging/__init__.py)
owns the offline inventory and explicitly approved pull for one prepared attempt.
`Catalog` reads the selected YAML or invokes the deferred worker inventories.
`Staging.stage_images` binds that catalog to the cold provider, preserves the
original admission and records the current staging source digest separately.
`NodeImages` shares Docker and CRI readback with network qualification.
The [operator workflow](../minimal-preparation.md) has no new steps.

The remaining adapters under `scripts/providers/local_kind/minimal_demo/`
are tied to these callers.

- `image_catalog.py` binds Argo and delegation producers and serves the network
  and database render checks. Remove it once all four use the package directly.
- `image_staging.py` connects the bootstrap command to the operation deadline.
  Its `compat` bindings serve the Argo cycle's historical receipt and live
  identity checks. Retire them after the Argo migration (#291) and pinned command
  replay (#305).

### Minimal-demo network qualification

[MinimalNetwork](../../src/k8s_infrastructure_provider/minimal_network/__init__.py)
uses the selected bootstrap, its `HostMonitor` and the staged image reader.
`NetworkRun` carries the target, original node journals and receipt through
one locked attempt. Each completed phase updates that private receipt.
Helm renders once and returns the checked resource ledger. Kubernetes rollout
status alone cannot prove the original initializer image IDs, node peaks or
traffic outcomes. The provider checks those identities across startup and
returns a bounded installation. The
[MinimalQualification runner](../../src/k8s_infrastructure_qualification/network/__init__.py)
uses the same traffic and TLS probes as isolated networking. The existing
[preview, execution and recovery steps](../minimal-network.md) still apply.

The [checkout adapter](../../scripts/providers/local_kind/minimal_demo/network.py)
binds the deferred `scripts.network qualify` route. Database and delegation
still use the inventory, image and receipt operations. Keep the compatibility
imports until those callers use the installed packages and the #305 archive
and wheel review confirms removal is safe. The old `scripts.minimal_network`
path remains an alias for the same objects.

### Minimal-demo database qualification

[MinimalDatabase](../../src/k8s_infrastructure_provider/minimal_database/__init__.py)
continues the admitted network attempt under its target lock and deadline.
Kustomize supplies the overlays. The shared Pod ledger charges initialization
to one controller at a time. Kubernetes checks placement and admission, while
the provider records the drain before scaling the same Deployment back up.
[ControllerProbes](../../src/k8s_infrastructure_qualification/database/__init__.py)
checks webhook trust, current issuance and plugin selection. CA injection
compares decoded bytes with the public cluster CA. No private keys are needed.
See [failure recovery](../minimal-database.md) for the retained checkpoint.

The [checkout bindings](../../scripts/providers/local_kind/minimal_demo/database/qualification.py)
keep `scripts.minimal_database*` imports for the database CLI, asset accounting
and registered database admission. Retire these after command composition
moves in #297 and #305 verifies pinned archive and wheel callers.

### Bounded resource peaks

The [peak provider](../../src/k8s_infrastructure_provider/resource_peaks/__init__.py)
owns one foreground sampling window. `Command` previews offline or confirms
an exact disposable target and writes private JSONL. `Sampler` binds the
original cold admission, samples within the deadline and rechecks identity.
`summarize` derives evidence without I/O. Argo owns its acceptance decision.
No collector service or additional operator step is required.

- `scripts.resource_peaks` and the minimal-demo `resource_peaks.py` adapter
  serve the [operator command](../minimal-resource-peaks.md), the Argo cycle
  child, receipt verification and the staging deadline. The adapters bind
  one selected provider. Retire the Argo bindings after #291 and the command
  after all pinned archive callers pass replacement replay (#305).
- `scripts.peak_observation` and the minimal-demo `peak_observation.py`
  adapter retain attempt projection and limits for Argo until its inventory
  and evidence readers use the package and pinned imports retire (#305).

The shared runtime bounds kubectl output and terminates the owned process
group. Only the anonymous configuration descriptor is inherited. A node
directory is held open for its counter and Pod scope reads. A changed
lifetime invalidates the frame even when counters are missing. Preserve the
private receipt prefix and check the original target before a new window.

### Isolated kind consumer compatibility

The [isolated provider](../../src/k8s_infrastructure_provider/isolated/__init__.py)
owns profile validation, private state, runtime checks, lifecycle and command
dispatch. `scripts.consumer_kind` still serves FleetIQ D06 and the laptop
runbook. The five modules under `scripts/providers/local_kind/` bind that
archive to the package. `profile` selects the checkout, pinned node image,
capacity policy and minimal-demo patch. `runtime` supplies the bounded runner,
`state` supplies the transition guard, `lifecycle` defers capacity and network
hooks until creation, and `cli` exposes the same preview and execute routes.
The four `scripts.consumer_*` import redirects below still support dependent
capabilities. Retire each binding only after its callers switch, the pinned
archive replay passes and the removal review in Q19 approves it.

### Network compatibility and evidence

The [network provider](../../src/k8s_infrastructure_provider/network/__init__.py)
binds the reviewed releases and scheduler envelopes through `Assets`. `Network`
checks node ownership before readiness, applies missing schemas and waits for
all of them with one bounded kubectl invocation. It checks the GatewayClass
again after discovery. A health result describes controllers only.

The [qualification package](../../src/k8s_infrastructure_qualification/network/__init__.py)
uses the selected target and kubectl adapter to exercise both directions of
policy, the foreign route, verified loopback TLS and private ingress. Every
route parent must supply the requested condition at the current generation.
No host trust changes are made. The offline Helm fixture exercises the render
contract. Only an explicit live run can produce traffic evidence.

Keep `scripts.network` and the bounded `scripts.network_assets` worker for
FleetIQ D06 and the minimal-demo pipeline. The seven modules under
`scripts/capabilities/network/` bind checkout inputs, deferred minimal-demo
calls and historical imports for those callers, registered qualification and
database bootstrap. Retire each adapter after its last caller migrates and
the archive and wheel replays pass the Q19 removal review.

### Database compatibility and evidence

The [database provider](../../src/k8s_infrastructure_provider/database/__init__.py)
uses the common asset reader and reviewed Kustomize overlays. It checks the
controller inventory, non-default Retain class and authorized namespaces.
The registered plan compares the standard-library pin validator with the
reviewed Git blob before executing it in isolation.

The [qualification package](../../src/k8s_infrastructure_qualification/database/__init__.py)
checks a primary restart and reads a marker after a guarded volume rebind.
Registered and isolated targets share the rebind procedure. Offline fixtures
exercise the failure paths. A live result only covers the tested target.
Consumers own backup, restore and application prune acceptance.

Keep `scripts.database`, the bounded `scripts.database_assets` worker and
the six adapters under `scripts/capabilities/database/` for FleetIQ D06,
minimal-demo, delegated Argo, registered targets and audit callers. They
bind checkout inputs, target-scoped operations and historical imports.
Retire each after its last caller migrates and the archive and wheel
replays pass the Q19 removal review.

### Delegated Argo compatibility and evidence

The [delegated Argo provider](../../src/k8s_infrastructure_provider/delegated_argo/__init__.py)
binds the reviewed pins, local Kustomize overlays and explicit delegation.
Its renderer derives CEL guards from the selected Workflow CRD. The provider
checks policy generations and binding scope before granting release access.
The [qualification package](../../src/k8s_infrastructure_qualification/delegated_argo/__init__.py)
owns SubjectAccessReviews, server-side submission checks, restart, approval
and execution evidence. Offline replays verify the decisions with fixtures.
A live verdict requires an explicitly authorized disposable run.

Keep the seven adapters under `scripts/capabilities/delegated_argo/` for the
FleetIQ D06 command and imports, database namespace opt-in, registered
qualification, audit and minimal-demo. They bind the selected checkout,
target-scoped kubectl, readiness deadlines and deferred lifecycle fence.
The policy and schema aliases preserve the original imports. Remove each
adapter after its last caller migrates and the archive and wheel replays
pass the Q19 review.

### Registered database compatibility and evidence

Only an opted-in registered checkout prepares database assets. The
[database provider](../../src/k8s_infrastructure_provider/database/__init__.py)
uses the selected checkout's bounded release files, Kustomize renderer,
installer and inventory. The
[qualification package](../../src/k8s_infrastructure_qualification/database/__init__.py)
checks controller placement and the neutral PostgreSQL primary, writes and
reads the marker, and reuses the UID-guarded retention probe. Offline replay
covers both packages with fixture responses. Live qualification remains
a separate, explicitly authorized operation.

Keep `scripts/providers/local_kind/registered_database.py` for the registered
coordinator. It binds the checkout deadline, driver release, admission and
ownership checks to the public packages. Remove it after the coordinator
migrates in #297 and the Q19 archive and wheel review in #305 confirms
there are no remaining callers.

## Q1. Use canonical imports in provider implementation

**Agreed.** The first PR redirects six legacy module names across five
implementation files. The compatibility modules already expose the
same module objects as the canonical imports.

| Implementation caller | Import directly from |
|:--|:--|
| [Database runtime](../../scripts/capabilities/database/runtime.py) | `scripts.capabilities.host_admission.policy` |
| [Minimal-demo network](../../scripts/providers/local_kind/minimal_demo/network.py) | `scripts.capabilities.host_admission` policy and observation |
| [Minimal-demo database qualification](../../scripts/providers/local_kind/minimal_demo/database/qualification.py) | `scripts.capabilities.host_admission` policy and observation |
| [Delegated Argo renderer](../../scripts/capabilities/delegated_argo/render.py) | `scripts.providers.local_kind.minimal_demo.argo` assets and fencing |
| [OpenTofu rehearsal state](../../scripts/providers/local_kind/iac_pilot/state.py) | `k8s_infrastructure_provider.runtime.records` shared with profile transition |

Keep the existing deferred imports in their branches, including the
Argo renderer's minimal-demo branch. Preserve the legacy adapters,
documented commands, generated Docker wrapper and worker invocation
paths, and the [Perfeng source and archive contract](provider-consumer-pin-qualification.md).

The [host admission package](harness.md#verify-physical-host-admission)
owns accounting, measurement and CLI behavior. The three
`scripts/capabilities/host_admission/` bindings keep `evaluate`, `host_id`,
the CLI and shared observation state available to preparation, peak
collection and existing imports. Audit those consumers and pins in #305
before retiring compatibility names. Keep the documented routes supported.

The minimal-bootstrap source digest includes the paths and bytes of
Python files under `scripts/` and package code and data under `src/`.
Changes to these inputs produce a new digest. Use the original reviewed revision for in-flight requests and
receipts. Generate a fresh request for a new run on the new revision.
See the [minimal bootstrap runbook](../minimal-bootstrap.md).

## Q2. Verify the import-only PR offline

**Agreed.** Use the existing host-admission, delegated Argo and OpenTofu
rehearsal fixtures and the normal repository checks. Replay representative
affected commands from the original and updated archives. Compare output
and exit status with identical inputs, including the existing refusal
for a request bound to a stale source digest.

Check that each of the six legacy imports still returns the same module
object as its canonical import.

## Q3. Migrate ordinary tests in a separate PR

**Agreed.** Move provider behavior tests and their mock targets to the
canonical modules in a follow-up PR. Keep focused compatibility tests
that exercise the legacy imports, public commands and worker entry
points directly.

## Q4. Inventory compatibility routes before retirement

**Agreed.** Record each route's canonical replacement, known callers,
and support status. An import-only adapter becomes a retirement
candidate after known callers have migrated and affected consumer
replays pass. Keep routes whose usage is uncertain.

Documented imports are public interfaces. Preserve
`scripts.host_admission.evaluate()` from the [host-admission guide](../host-admission.md)
and `scripts.host_observation.host_id()` from the
[minimal-bootstrap runbook](../minimal-bootstrap.md).

## Q5. Keep checkout and Git archive execution

**Agreed.** Organize the implementation under the existing `scripts/`
package. Keep the current checkout workflow and the
[Perfeng archive launcher](provider-consumer-pin-qualification.md)
as supported ways to run it. Revisit an installable `src/` layout
if a consumer needs to install and run the tooling independently of
a checkout.

[#265](https://github.com/stanimirivanov/k8s-infrastructure/issues/265)
adds an [installable library slice](harness.md#install-the-library-slice) for new
consumers. The checkout and Git archive remain supported for existing commands.

## Q6. Keep the compatibility inventory in this plan

**Agreed.** Use one row per import-only adapter to record its canonical
replacement, known callers, and evidence for retaining or retiring the
route. Reference the existing
[harness inventory](../../harness/manifest.toml) for commands and
workers.

### Import-only compatibility inventory

The audit covers provider revision
[`3d52b381`](https://github.com/stanimirivanov/k8s-infrastructure/tree/3d52b3818fdee47b743001518b0bb084d25964b0).
Of its 73 top-level Python files, 41 replace their module with the
implementation listed below, 20 are command or worker adapters, 11
contain implementation, and one initializes the package. The
[harness inventory](../../harness/manifest.toml) and its
compatibility entries identify the command and worker paths.

**Supported** marks an explicitly documented Python import. **Retained**
marks evidence of an existing caller or pin. **Retained (uncertain)** marks
a route with unverified import usage. The caller column records tracked
baseline imports, test imports and string mocks, and dependencies found
inside the reviewed consumer pins. A command listed under a consumer pin
may reach the old route through another provider module. At this baseline,
the five implementation files covered by [#174][redirects] and the fixture
migration in [#175][test-migration] are still pending. Review each route
again after those changes land. Retirement requires both caller migration
and affected consumer replay, followed by [separate removal approval](#q19-approve-adapter-retirements-by-capability-family).
The inventory currently proposes zero retirement candidates.

| Old import | Canonical replacement | Known callers | Support status | Evidence |
|:--|:--|:--|:--|:--|
| `scripts.consumer_lifecycle` | `scripts.providers.local_kind.lifecycle` | FleetIQ D06 kind, network, database and delegated Argo commands. Fixtures include [bounded bootstrap](../../tests/test_bounded_bootstrap.py), [consumer kind](../../tests/test_consumer_kind.py), [host admission](../../tests/test_host_admission.py), [minimal bootstrap](../../tests/test_minimal_bootstrap.py), [profile transition](../../tests/test_profile_transition.py) | Retained | Fixture imports and string mock. The D06 `scripts.consumer_kind` and `scripts.network_runtime` modules import this path. |
| `scripts.consumer_profile` | `scripts.providers.local_kind.profile` | FleetIQ D06 kind, network, database and delegated Argo commands. Fixtures include [bounded bootstrap](../../tests/test_bounded_bootstrap.py), [capacity qualification](../../tests/test_capacity_qualification.py), [consumer kind](../../tests/test_consumer_kind.py), [database](../../tests/test_database.py), [delegated argo](../../tests/test_delegated_argo.py), [host admission](../../tests/test_host_admission.py), [minimal argo](../../tests/test_minimal_argo.py), [minimal argo assets](../../tests/test_minimal_argo_assets.py), [minimal bootstrap](../../tests/test_minimal_bootstrap.py), [minimal database](../../tests/test_minimal_database.py), [minimal database ca](../../tests/test_minimal_database_ca.py), [minimal database probes](../../tests/test_minimal_database_probes.py), [minimal delegation](../../tests/test_minimal_delegation.py), [minimal network](../../tests/test_minimal_network.py), [minimal profile](../../tests/test_minimal_profile.py), [network](../../tests/test_network.py), [node capacity](../../tests/test_node_capacity.py), [profile transition](../../tests/test_profile_transition.py), [resource peaks](../../tests/test_resource_peaks.py), [transition drill](../../tests/test_transition_drill.py) | Retained | Fixture imports. The D06 `scripts.consumer_kind` and other CLI modules import this path. |
| `scripts.consumer_runtime` | `scripts.providers.local_kind.runtime` | FleetIQ D06 kind, network, database and delegated Argo commands. Fixtures include [bounded bootstrap](../../tests/test_bounded_bootstrap.py), [consumer kind](../../tests/test_consumer_kind.py), [database](../../tests/test_database.py), [minimal bootstrap](../../tests/test_minimal_bootstrap.py), [minimal database](../../tests/test_minimal_database.py), [minimal delegation](../../tests/test_minimal_delegation.py), [minimal network](../../tests/test_minimal_network.py), [minimal profile](../../tests/test_minimal_profile.py), [network](../../tests/test_network.py), [node capacity](../../tests/test_node_capacity.py), [profile transition](../../tests/test_profile_transition.py), [transition drill](../../tests/test_transition_drill.py) | Retained | Fixture imports and string mocks. The D06 `scripts.consumer_lifecycle` and `scripts.kubernetes` modules import this path. |
| `scripts.consumer_state` | `scripts.providers.local_kind.state` | FleetIQ D06 kind, network, database and delegated Argo commands. Fixtures include [consumer kind](../../tests/test_consumer_kind.py), [minimal bootstrap](../../tests/test_minimal_bootstrap.py), [minimal network](../../tests/test_minimal_network.py), [minimal profile](../../tests/test_minimal_profile.py), [profile transition](../../tests/test_profile_transition.py), [resource peaks](../../tests/test_resource_peaks.py) | Retained | Fixture imports and string mocks. The D06 `scripts.consumer_lifecycle` and `scripts.consumer_runtime` modules import this path. |
| `scripts.database_policy` | `scripts.capabilities.database.policy` | FleetIQ D06 database and delegated Argo commands. Fixtures include [database](../../tests/test_database.py) | Retained | Fixture import. The D06 `scripts.database` and `scripts.delegated_argo_runtime` modules import this path. |
| `scripts.database_qualification` | `scripts.capabilities.database.qualification` | FleetIQ D06 database command. Fixtures include [database](../../tests/test_database.py) | Retained | Fixture import. The D06 `scripts.database` module imports this path. |
| `scripts.database_runtime` | `scripts.capabilities.database.runtime` | FleetIQ D06 database and delegated Argo commands. Fixtures include [database](../../tests/test_database.py), [minimal database probes](../../tests/test_minimal_database_probes.py) | Retained | Fixture imports. The D06 `scripts.database` and `scripts.delegated_argo_runtime` modules import this path. |
| `scripts.delegated_argo_config` | `scripts.capabilities.delegated_argo.config` | FleetIQ D06 database and delegated Argo commands. Fixtures include [database](../../tests/test_database.py), [delegated argo](../../tests/test_delegated_argo.py), [minimal argo](../../tests/test_minimal_argo.py), [minimal argo assets](../../tests/test_minimal_argo_assets.py), [minimal bootstrap](../../tests/test_minimal_bootstrap.py), [network](../../tests/test_network.py) | Retained | Fixture imports. The D06 database and delegated Argo command modules import this path. |
| `scripts.delegated_argo_policy` | `scripts.capabilities.delegated_argo.policy` | FleetIQ D06 delegated Argo command. Fixtures include [database](../../tests/test_database.py), [delegated argo](../../tests/test_delegated_argo.py), [network](../../tests/test_network.py) | Retained | Fixture imports. The D06 `scripts.delegated_argo_render` module uses this path. Later FleetIQ docs cite a pinned [RBAC source reference][fleetiq-rbac]. |
| `scripts.delegated_argo_qualification` | `scripts.capabilities.delegated_argo.qualification` | FleetIQ D06 delegated Argo command. Fixtures include [delegated argo](../../tests/test_delegated_argo.py) | Retained | Fixture import. The D06 `scripts.delegated_argo` module imports this path. |
| `scripts.delegated_argo_render` | `scripts.capabilities.delegated_argo.render` | FleetIQ D06 delegated Argo command. Fixtures include [delegated argo](../../tests/test_delegated_argo.py), [minimal argo assets](../../tests/test_minimal_argo_assets.py) | Retained | Fixture imports. The D06 `scripts.delegated_argo` and `scripts.delegated_argo_runtime` modules import this path. |
| `scripts.delegated_argo_runtime` | `scripts.capabilities.delegated_argo.runtime` | FleetIQ D06 delegated Argo command. Fixtures include [delegated argo](../../tests/test_delegated_argo.py) | Retained | Fixture import. The D06 `scripts.delegated_argo` module imports this path. |
| `scripts.delegated_argo_schema` | `scripts.capabilities.delegated_argo.schema` | FleetIQ D06 delegated Argo command | Retained | Pinned `scripts.delegated_argo_policy` uses this path in the FleetIQ D06 delegated Argo command. Current use remains uncertain. |
| `scripts.host_admission` | `scripts.capabilities.host_admission.policy` | [database runtime](../../scripts/capabilities/database/runtime.py), [minimal-demo network](../../scripts/providers/local_kind/minimal_demo/network.py), [minimal-demo database qualification](../../scripts/providers/local_kind/minimal_demo/database/qualification.py). Fixtures include [host admission](../../tests/test_host_admission.py), [minimal argo](../../tests/test_minimal_argo.py), [minimal bootstrap](../../tests/test_minimal_bootstrap.py), [minimal database](../../tests/test_minimal_database.py), [resource peaks](../../tests/test_resource_peaks.py) | Supported | Documented `evaluate()` import in the [host-admission guide](../host-admission.md#commands-and-prerequisites). Deferred database runtime import and two qualification imports await [#174][redirects]. |
| `scripts.host_observation` | `scripts.capabilities.host_admission.observation` | [minimal-demo network](../../scripts/providers/local_kind/minimal_demo/network.py), [minimal-demo database qualification](../../scripts/providers/local_kind/minimal_demo/database/qualification.py). Fixtures include [host admission](../../tests/test_host_admission.py), [resource peaks](../../tests/test_resource_peaks.py) | Supported | Documented `host_id()` import in the [minimal-bootstrap runbook](../minimal-bootstrap.md). A fixture invokes that import in a Python `-c` argument and mocks `observe` by its string path. Two provider imports await [#174][redirects]. |
| `scripts.iac_pilot_runtime` | `scripts.providers.local_kind.iac_pilot.runtime` | Fixtures include [iac pilot](../../tests/test_iac_pilot.py) | Retained | Historical constructor and plan checks used by [pilot boundaries](../../tests/test_pilot_boundaries.py). |
| `scripts.iac_pilot_state` | `scripts.providers.local_kind.iac_pilot.state` | Fixtures include [iac pilot](../../tests/test_iac_pilot.py) | Retained | Fixture import. |
| `scripts.kubelet_serving` | `scripts.capabilities.resource_metrics.serving` | Perfeng pinned metrics health. Fixtures include [resource metrics](../../tests/test_resource_metrics.py) | Retained | Fixture import and string mocks. Perfeng-pinned `scripts.resource_metrics` imports this path. |
| `scripts.metrics_certificates` | `scripts.capabilities.resource_metrics.certificates` | Perfeng pinned metrics health. Fixtures include [resource metrics](../../tests/test_resource_metrics.py) | Retained | Fixture import and string mocks. Perfeng-pinned metrics launcher and serving module import this path. [Dependency policy](dependency-policy.md) cites the source file. |
| `scripts.minimal_argo_assets` | `scripts.providers.local_kind.minimal_demo.argo.assets` | [delegated Argo renderer](../../scripts/capabilities/delegated_argo/render.py). Fixtures include [minimal argo assets](../../tests/test_minimal_argo_assets.py) | Retained | Deferred renderer import in the minimal-demo branch awaits [#174][redirects]. Fixture import. |
| `scripts.minimal_argo_fence` | `scripts.providers.local_kind.minimal_demo.argo.fence` | [delegated Argo renderer](../../scripts/capabilities/delegated_argo/render.py). Fixtures include [minimal argo assets](../../tests/test_minimal_argo_assets.py) | Retained | Deferred renderer import in the minimal-demo branch awaits [#174][redirects]. Fixture import. |
| `scripts.minimal_argo_qualification` | `scripts.providers.local_kind.minimal_demo.argo.qualification` | Fixtures include [minimal argo](../../tests/test_minimal_argo.py) | Retained | Fixture imports. |
| `scripts.minimal_database` | `scripts.providers.local_kind.minimal_demo.database.qualification` | Fixtures include [minimal database](../../tests/test_minimal_database.py) | Retained | Fixture imports and string mocks. |
| `scripts.minimal_database_ca` | `scripts.providers.local_kind.minimal_demo.database.ca` | Fixtures include [minimal database ca](../../tests/test_minimal_database_ca.py) | Retained | Fixture import. |
| `scripts.minimal_database_probes` | `scripts.providers.local_kind.minimal_demo.database.probes` | Fixtures include [minimal database probes](../../tests/test_minimal_database_probes.py) | Retained | Fixture imports. |
| `scripts.minimal_database_resources` | `scripts.providers.local_kind.minimal_demo.database.resources` | Fixtures include [minimal database](../../tests/test_minimal_database.py) | Retained | Fixture imports. |
| `scripts.minimal_delegation_policy` | `scripts.providers.local_kind.minimal_demo.delegation.policy` | Fixtures include [minimal delegation](../../tests/test_minimal_delegation.py) | Retained | Fixture import. FleetIQ documents pinned [admission and role source][fleetiq-delegation]. |
| `scripts.minimal_delegation_probe` | `scripts.providers.local_kind.minimal_demo.delegation.probe` | — | Retained (uncertain) | The literal and dynamic caller scans found only the adapter itself. External use remains unverified. |
| `scripts.minimal_delegation_storage` | `scripts.providers.local_kind.minimal_demo.delegation.storage` | Fixtures include [minimal delegation storage](../../tests/test_minimal_delegation_storage.py) | Retained | Fixture imports `validate_binding`. The embedded worker has its own preserved path. |
| `scripts.minimal_foundation` | `scripts.providers.local_kind.minimal_demo.foundation` | — | Retained (uncertain) | The [minimal-network guide](../minimal-network.md) links to the source path. Import use remains unverified. |
| `scripts.minimal_network` | `scripts.providers.local_kind.minimal_demo.network` | Fixtures include [minimal network](../../tests/test_minimal_network.py) | Retained | Fixture imports. |
| `scripts.network_fixtures` | `scripts.capabilities.network.fixtures` | FleetIQ D06 network command. Fixtures include [minimal network](../../tests/test_minimal_network.py), [network](../../tests/test_network.py) | Retained | Fixture imports. The D06 `scripts.network_qualification` module imports this path. [Dependency policy](dependency-policy.md) links to the source path. |
| `scripts.network_qualification` | `scripts.capabilities.network.qualification` | FleetIQ D06 network command. Fixtures include [network](../../tests/test_network.py) | Retained | Fixture import. The D06 `scripts.network` module imports this path. |
| `scripts.network_resources` | `scripts.capabilities.network.resources` | Fixtures include [minimal network](../../tests/test_minimal_network.py) | Retained | Fixture import of the stage-fit and rendered-bounds module. Keep those existing calls during the resource accounting move. |
| `scripts.network_runtime` | `scripts.capabilities.network.runtime` | FleetIQ D06 kind, network, database and delegated Argo commands. Fixtures include [consumer kind](../../tests/test_consumer_kind.py), [network](../../tests/test_network.py) | Retained | Fixture import and string mocks. The D06 `scripts.consumer_lifecycle`, `scripts.network` and `scripts.database_runtime` modules import this path. |
| `scripts.network_tls` | `scripts.capabilities.network.tls` | FleetIQ D06 network command. Fixtures include [network tls](../../tests/test_network_tls.py) | Retained | Fixture import and string mocks. The D06 `scripts.network` and `scripts.network_qualification` modules import this path. |
| `scripts.peak_observation` | `scripts.providers.local_kind.minimal_demo.peak_observation` | Fixtures include [resource peaks](../../tests/test_resource_peaks.py) | Retained | Fixture imports. |
| `scripts.profile_transition_model` | `scripts.providers.local_kind.transition.model` | Fixtures include [minimal profile](../../tests/test_minimal_profile.py), [profile transition](../../tests/test_profile_transition.py), [transition drill](../../tests/test_transition_drill.py) | Retained | Fixture imports. |
| `scripts.profile_transition_private` | `scripts.providers.local_kind.transition.private` | Fixtures include [profile transition](../../tests/test_profile_transition.py), [profile transition shell](../../tests/test_profile_transition_shell.py) | Retained | Fixture imports, including the transition shell fixtures. |
| `scripts.profile_transition_runtime` | `scripts.providers.local_kind.transition.runtime` | Fixtures include [minimal profile](../../tests/test_minimal_profile.py), [profile transition](../../tests/test_profile_transition.py), [transition drill](../../tests/test_transition_drill.py) | Retained | Fixture imports. |
| `scripts.profile_transition_state` | `scripts.providers.local_kind.transition.state` | Fixtures include [minimal profile](../../tests/test_minimal_profile.py), [profile transition](../../tests/test_profile_transition.py), [transition drill](../../tests/test_transition_drill.py) | Retained | Fixture imports. |

### Caller and pin evidence

- Compare tracked top-level Python files with `harness/manifest.toml`.
  Read each import-only adapter's `_implementation` assignment and check
  that both import paths resolve to the same module object in the locked
  Python environment. All 41 identities matched for this baseline.
- Scan provider code, harness code and tests for absolute and relative
  `import` and `from` statements, including imports inside functions.
  Search tracked docs, CI, Make, Just and shell files for dotted module
  names, paths and `python -m` commands. Check Python strings and computed
  dispatch for `import_module`, `__import__`, `runpy`, subprocess module
  and `-c` arguments, mock targets, and generated Python. The host
  observation fixture embeds its public import in `-c`. The harness uses
  manifest-based [dynamic dispatch](../../harness/checks.py).
- The network and database asset code starts `scripts.network_assets`
  and `scripts.database_assets` through `python -m`. The [generated Docker
  wrapper](../../src/k8s_infrastructure_provider/cold_start/_docker.py)
  imports `scripts.bounded_docker`. The [storage
  fixture](../../tests/test_minimal_delegation_storage.py) imports
  `scripts.minimal_delegation_storage_worker` and compiles the embedded
  [storage worker source](../../scripts/providers/local_kind/minimal_demo/delegation/storage_worker.py)
  selected by the [storage qualification](../../scripts/providers/local_kind/minimal_demo/delegation/storage.py).
  All of these are worker paths represented in the harness inventory.
- Perfeng revision [`27a53f7`][perfeng-source] selects provider
  [`59b1754`][perfeng-provider]. Its [lock][perfeng-lock] and
  [archive launcher][perfeng-launcher] select `scripts/local_kind.py`,
  `scripts/argocd.py` and the `scripts.resource_metrics` command. The same
  selections were present at Perfeng `origin/main` revision `58ab60e`. Argo CD
  imports `scripts.argocd_status`. The metrics command reaches
  `scripts.kubelet_serving` and `scripts.metrics_certificates` inside the
  original pin. The current checkout binds those imports and the separate
  `scripts.metrics_chart` verification route to the
  [installed metrics API](harness.md#verify-the-resource-metrics-package).
  Keep the adapters until #305 checks all pins and fixture imports.
  The [pinned source contract](provider-consumer-pin-qualification.md)
  describes the literal reader and checkout, state and archive behavior.
  The real lock reader accepted the original pin. The real archive launcher
  ran four kind, three Argo CD and one metrics preview in a temporary
  checkout with fresh state. Each command omitted `--execute`.
- FleetIQ deploy revision [`a705260`][fleetiq-source] documents four
  [D06 command previews][fleetiq-preview] and pins provider
  [`41c558a`][fleetiq-provider] in the [target inputs][fleetiq-target].
  Checked both that deploy revision and the local deploy checkout at
  `07ed64ab57f2fd0d4d40c9298e98cd257a277ce2` for direct imports and command uses. Tracing
  static imports in the D06 provider archive found the internal paths
  named in the table. The separately reviewed minimal-demo docs reference
  provider files by immutable revision and invoke the documented
  `minimal_delegation` command. The D06 Git TAR matched the published
  SHA-256. The four documented commands reported `execution: not-performed`
  using that archive, the checked-in delegation, and a scratch state root.
  [Data runbook][fleetiq-data] · [Pinned RBAC][fleetiq-rbac] ·
  [Pinned admission][fleetiq-delegation]

This evidence covers the named tracked revisions. Dynamic routes in
other checkouts, private operator scripts, and external consumers remain
unverified. The original-pin previews establish those preserved command
paths. Use a replay of the affected consumer boundaries on the candidate
revision to qualify a future retirement.

[redirects]: https://github.com/stanimirivanov/k8s-infrastructure/issues/174
[test-migration]: https://github.com/stanimirivanov/k8s-infrastructure/issues/175
[perfeng-source]: https://github.com/stanimirivanov/perfeng-environment/tree/27a53f79051bc158e0800b49c93200420571c474
[perfeng-provider]: https://github.com/stanimirivanov/k8s-infrastructure/tree/59b175492aad9d4b0900d03fe04dd0b2ff60c8eb
[perfeng-lock]: https://github.com/stanimirivanov/perfeng-environment/blob/27a53f79051bc158e0800b49c93200420571c474/deployments/local-infrastructure.json
[perfeng-launcher]: https://github.com/stanimirivanov/perfeng-environment/blob/27a53f79051bc158e0800b49c93200420571c474/scripts/infrastructure_runtime.py
[fleetiq-source]: https://github.com/stanimirivanov/fleetiq-deploy/tree/a705260a2af6cd4953ba4004d91b21b0a959c22f
[fleetiq-provider]: https://github.com/stanimirivanov/k8s-infrastructure/tree/41c558a54bc923fa69d7afc42bc663b763c3add5
[fleetiq-preview]: https://github.com/stanimirivanov/fleetiq-deploy/blob/a705260a2af6cd4953ba4004d91b21b0a959c22f/docs/operations/d06-target-preview.md#replay-the-native-offline-previews
[fleetiq-target]: https://github.com/stanimirivanov/fleetiq-deploy/blob/a705260a2af6cd4953ba4004d91b21b0a959c22f/environments/local-installation/target.json
[fleetiq-data]: https://github.com/stanimirivanov/fleetiq-deploy/blob/a705260a2af6cd4953ba4004d91b21b0a959c22f/docs/operations/minimal-demo-data.md
[fleetiq-rbac]: https://github.com/stanimirivanov/fleetiq-deploy/blob/a705260a2af6cd4953ba4004d91b21b0a959c22f/docs/operations/minimal-demo-rebuild-current-pilot.md#L403
[fleetiq-delegation]: https://github.com/stanimirivanov/fleetiq-deploy/blob/a705260a2af6cd4953ba4004d91b21b0a959c22f/docs/operations/minimal-demo-operator-baseline.md#L312-L313

## Q7. Move local-kind capacity first

The [capacity provider](../../src/k8s_infrastructure_provider/capacity/__init__.py)
owns the accounting policy, foundation inventory, explicit repair and command
dispatch. `Repair` uses the selected isolated lifecycle for ownership, limits
and bounded commands. `Command` accepts preview and execution callbacks for
the [disposable scheduler proof](../../src/k8s_infrastructure_qualification/capacity/__init__.py).
Only `qualify` loads that adapter and its network image selection.
No profile enables creation-time patches after the [#259 trials](../node-capacity.md#live-comparison-and-decision).

## Q8. Move the capacity modules together

The three grouped adapters under `scripts/providers/local_kind/capacity/`
also serve the original module names. Keep each until its callers have
migrated and Q19 proves archive compatibility.

| Adapter and original route | Remaining callers and reason |
| --- | --- |
| `policy` / `scripts.node_capacity` | Profile, readiness, network and transition callers use the same provider quantity parser, constants and envelope calculations. |
| `cli` / `scripts.consumer_capacity` | Operators use `apply`, `health` and `qualify`. Fresh lifecycle and minimal bootstrap defer repair until ownership is established. Transition recovery also reads the original configs. |
| `qualification` / `scripts.capacity_qualification` | The command and compatibility fixtures use the selected checkout's image pins and the same repair instance. |

## Q9. Verify capacity command and import parity

**Agreed.** Compare archived `apply`, `health`, and `qualify`
previews before and after the move. Match output, exit status, and
refusal behavior. Verify that the legacy imports resolve to the same
module objects as the canonical imports.

Run the existing [capacity](../../tests/test_node_capacity.py),
[capacity qualification](../../tests/test_capacity_qualification.py),
[retained-transition](../../tests/test_profile_transition.py), and
[network resource-accounting](../../tests/test_minimal_network.py)
fixtures.

### Retained profile transitions (#276)

The [transition runbook](../retained-profile-transition.md) uses
`scripts.consumer_transition` for preview, inspection, apply and recovery.
Its grouped adapter binds the selected checkout's profiles and capacity
operations to `k8s_infrastructure_provider.transition`. The same journal
fences ordinary lifecycle calls through the local kind state adapter.
The four `scripts.profile_transition_*` imports above preserve fixture and
archive compatibility. Keep these routes until the Q19 caller and pin
checks permit retirement.

Only `scripts.consumer_transition_drill` binds
`k8s_infrastructure_qualification.transition.Drill`. It can stop a fresh
disposable apply after a successful effect. Recovery always uses the
ordinary provider command. The [package harness](../../harness/tests/installable_package.py)
replays both paths with synthetic nodes, private temporary state and real
Linux file guards. An interrupted request stays on its original provider
revision, even when the journal format is unchanged.

## Q10. Share the Kubernetes quantity parser

**Agreed.** In a follow-up to the capacity move, put `quantity()` in
`scripts/kube/quantities.py`. Preserve the existing
`scripts.node_capacity.quantity` import, accepted units, exact arithmetic,
and rejection rules. Local kind owns the scheduler envelope, kubelet
reservations, and capacity-repair policy.

## Q11. Pass the local-kind envelope into network staging

**Agreed.** Local kind resolves each node role's scheduler CPU and memory
limits from the selected profile. Network staging uses those limits to
account for Cilium startup, replacement, and fixture loads.

Preserve the existing target-based `stage_fit()` and `rendered_bounds()`
calls through their compatibility route while internal callers move to
explicit inputs. Replay the existing network and minimal-demo database
resource reports, including the resource envelope recorded in the
network receipt.

## Q12. Separate Kubernetes object helpers and kind command execution

**Agreed.** Move `fingerprint()`, `contains()`, and `reference()` to
`scripts/kube/objects.py`. Keep those helpers independent of the
local-kind runtime. Put the `kube()` adapter under
`scripts/providers/local_kind/`, preserving its target kubeconfig,
context, and request timeout. Keep existing imports through
`scripts.kubernetes`.

## Q13. Group provider process cleanup and failure reporting

**Agreed.** Put subprocess cleanup in `scripts/runtime/processes.py`
and failure reporting in `scripts/runtime/diagnostics.py`. Preserve
the `scripts.process_tree` and `scripts.bootstrap_failure` imports,
timeout handling, and safe diagnostic fields.

Use the existing `scripts.local_kind.CommandFailure` class until the
pinned launcher gets its own design review. The legacy and relocated
code must recognize the same exception type.

## Q14. Move Argo Workflows first among controller capabilities

**Agreed.** Keep `python -m scripts.workflows` as the operator entry
point. [Workflows](../../src/k8s_infrastructure_provider/argo_workflows/__init__.py)
owns the namespaced pilot. The adapter in `scripts/capabilities/argo_workflows/`
binds the selected kind runner. Configuration verification imports its
selection and namespace checks. Registered qualification imports its verified
download. Keep the compatibility names until #305 checks those callers,
existing pins and the operator guide.

Replay [validation and both previews](../local-argo-workflows.md#offline-validation-and-preview)
from the extracted archive and a separate directory. Compare output with
the base after normalizing paths. Run the
[offline release tests](harness.md#verify-the-workflows-pilot) before a
separate upstream check.

## Q15. Place the configuration check with provider verification

**Implemented in #298.** The installed
[configuration API](../../src/k8s_infrastructure_provider/configuration/__init__.py)
coordinates the public profile, networking, database and Argo checks.
It compares the legacy and delegated releases before checking the Workflows
namespace against the same release read. No scheduler, kubeadm, cluster or
qualification adapter is required.

Keep `scripts/configuration_check.py` for `make configuration-check` and
the archived `python -m scripts.configuration_check` command.
`scripts/verification/configuration.py` supplies the selected checkout root
and literal kind and Argo CD identity pins, then prints the validated summary.
Retire those adapters only after their callers migrate and Q19 proves the
archive and installed routes remain compatible.

## Q16. Keep Perfeng selection at the pinned kind entry point

**Agreed.** Keep `scripts/local_kind.py` executable at its current path
with the literal `NAME`, `NODE_IMAGE`, `ACTIONS`, and `COMMAND_TIMEOUT`
assignments Perfeng reads. The adapter in
`scripts/providers/local_kind/perfeng.py` binds those literals to
`perfeng.Lifecycle` and `runtime.CommandRunner` from the selected source.
The same API ships in the wheel. The launcher owns no discovery or
health policy.

Preserve state-root and kubeconfig behavior. The launcher, runtime and
diagnostics share one `CommandFailure` class. See the
[Perfeng kind contract](provider-consumer-pin-qualification.md#local-kind-source-and-command).

## Q17. Group Argo CD behind its pinned entry point

The installed `k8s_infrastructure_provider.argo_cd.Bootstrap` checks the
selected overlay, cluster UID and namespace handoff. It uses server-side
apply. `argo_cd.Controllers` provides the pilot and bootstrap with one
controller inventory and bounded native rollout commands. On failure it
reads workload and Pod JSON for `rollout.workload_summary` to redact and
summarize.

Keep the executable `scripts/argocd.py` and literal `NAMESPACE`, `OWNER`
and `ACTIONS` for the Perfeng lock reader. The adapters under
`scripts/capabilities/argo_cd/` bind the selected kind runner and keep
`scripts.argocd` and `scripts.argocd_status` imports working for archived
callers, repository validation and the pilot. Retire these bindings and
`rollout.compat` only after checking remaining imports, migrating affected
pins and replaying their archives (#305).

Preserve namespace ownership checks, the pinned release and Redis
selection, bounded rollouts, and redacted diagnostics. See the
[Perfeng Argo CD contract](provider-consumer-pin-qualification.md#argo-cd-source-and-command).

### Registered native audit

The installed `k8s_infrastructure_qualification.registered_audit` package
owns the neutral Job witness. `audit_scope` validates the policy object and
`approved_scope` reads its private bytes and returns the same `AuditScope`
with their digest. `verify_capture` projects a bounded JSONL slice against
that scope and a live Job UID without calling Kubernetes. Invalid stages,
identities or windows raise `ValueError` without including event bodies.

Under the registered lock, `NativeSource` uses the caller's bounded Docker
and Kubernetes operations and private writer. `Witness.qualify` returns the
redacted receipt after UID-bound cleanup. `collect` checks the retained
proof before copying the private slice. Keep the existing kubectl client,
namespace identity check, RoleBinding builder and atomic registered writer.
See [audit custody](../registered-kind-targets.md#audit-scope-and-custody).

`scripts/providers/local_kind/registered_audit.py` binds those adapters for
`registered_qualification.py` and exposes the reviewed source and `compat`
aliases used by `minimal_demo/delegation/withdrawal_audit.py`. Migrate
qualification composition in #297. Retire the shim and compatibility exports
only after both callers migrate and their archived routes pass replay (#305).

## Q18. Verify pinned launcher changes with the real Perfeng caller

**Agreed.** For each pinned launcher PR, validate the original pin and
the candidate revision with the same compatibility fields. Use
Perfeng's real archive launcher to replay every kind and Argo CD action
in preview mode, from the archive and from a separate working directory.
Compare stdout, stderr and exit status with the archive root normalized.

Verify that the lock reader rejects a changed source path and an
imported substitute for a required literal. Use the existing
[Perfeng replay procedure](provider-consumer-pin-qualification.md#offline-replay-evidence).

## Q19. Approve adapter retirements by capability family

**Agreed.** Give each capability family's retirement PR a separate
approval. List the import paths proposed for removal, their canonical
replacements, evidence that known callers have migrated, and the
rollback check. Preserve documented commands, worker entry points, and
consumer-pinned source paths.

## Q20. Keep new implementation in its owning package

**Agreed.** Reserve new top-level Python files under `scripts/` for
documented commands, worker entry points, and supported compatibility
imports. Use the existing
[script-sprawl check](../../harness/README.md#repair-script-sprawl-violations)
for executable entries. Review new import-only adapters in their PRs.

## Q21. Verify and report the combined layout

**Agreed.** Compare the before-and-after inventory of top-level files
by implementation, supported interface, and retirement candidate.
Judge the layout by how easily maintainers can find implementations
and by whether retained routes still work.

### Top-level Python inventory

The before column uses the [Q6 audit baseline](#import-only-compatibility-inventory)
at `3d52b3818fdee47b743001518b0bb084d25964b0`. The combined column
uses the source digest below. The comparison uses tracked `scripts/*.py`
paths, their Python syntax trees, and the
[harness inventory](../../harness/manifest.toml).

| Classification | Before | Combined |
|:--|--:|--:|
| Implementation | 11 | 0 |
| Import-only compatibility adapters | 41 | 47 |
| Command or worker adapters | 20 | 25 |
| Package marker | 1 | 1 |
| **Total paths** | **73** | **73** |
| Retirement candidates | 0 | 0 |
| Retained import routes with uncertain use | 2 | 2 |

The exact set of 73 paths matched. Five implementations became
command adapters already registered in the harness inventory
(`argocd`, `configuration_check`, `consumer_capacity`,
`local_kind`, and `workflows`). Six became import adapters.

| Retained import under `scripts` | Canonical import under `scripts` |
|:--|:--|
| `argocd_status` | `capabilities.argo_cd.status` |
| `bootstrap_failure` | `runtime.diagnostics` |
| `capacity_qualification` | `providers.local_kind.capacity.qualification` |
| `kubernetes` | `kube.objects` and `providers.local_kind.kubernetes` |
| `node_capacity` | `providers.local_kind.capacity.policy` |
| `process_tree` | `runtime.processes` |

All 25 command and worker adapters are registered. The two unresolved
import routes, `scripts.minimal_delegation_probe` and
`scripts.minimal_foundation`, retain their [Q6 support status](#import-only-compatibility-inventory).
This delivery retires zero routes and preserves the existing consumer
pins.

### Consumer archive replays

- **Perfeng.** The real lock reader from [consumer revision
  `27a53f7`][perfeng-source] accepted the [original provider pin
  `59b1754`][perfeng-provider], the batch baseline, and the combined
  revision. It used the original lock fields and an in-memory revision
  substitution for the latter two. The real archive launcher extracted
  each archive and built isolated commands for kind `up`, `ensure`,
  `health`, and `down`, Argo CD `validate`, `bootstrap`, and `health`,
  and metrics `health`. Across all three archives and both working
  directories, all eight actions returned status zero with identical
  stdout and stderr after normalizing only the archive root.
- **FleetIQ.** The [D06 previews][fleetiq-preview] at [deploy revision
  `a705260`][fleetiq-source] ran with the published delegation fixture,
  profile, context, and port and a scratch state root. The TAR for
  [provider pin `41c558a`][fleetiq-provider] matched the published SHA-256
  `95de6cf55807579b5f3e1f6e31ce1da4e12ca7ccc1063db7d523b5223fadc926`.
  Kind `up` and network, database, and delegated Argo `apply` each
  returned status zero and `execution: not-performed` on the pin, the
  batch baseline, and the combined revision. All four outputs matched
  between the batch baseline and combined revision. The old pin also
  matched except for three kind fields that already differed from
  the batch baseline (`capacityPolicy`, `mutations`, and
  `schedulerEnvelopes`).

Both replays left their scratch state directories empty and made zero
native tool calls.

### Provider independence and source-bound recovery

The [provider independence check](harness.md#provider-independence)
verified this digest with and without `harness/`:

```text
sha256:9b1659e34e046003bbfdb6ab229078d6e998a6de63f8da0e2acae7fde3c0b509
```

Native discovery from the stripped archive passed 426 tests and
skipped 70 optional registered-kind and baseline Argo CD tests.
This invocation used the locked Python environment and Helm, with
loopback access for the TLS fixtures. It omitted the Just, Git
history, kubectl, and Argo CD manifest inputs for the optional suites.

The batch baseline digest was
`sha256:434b46a3638d95a9756db930b9bb70820efc9d37a314c26170d6676b9ad3779b`.
The combined revision refused a synthetic baseline-bound request
before provider access with the existing artifact mismatch diagnostic.
The original archive accepted the same request and cold-bootstrap
receipt up to the mocked host observation boundary. The ownership
state and receipt stayed byte-identical, and the fixture recorded
zero native tool calls. Continue an in-flight operation with its
original reviewed source or generate a fresh request as described in
the [minimal bootstrap runbook](../minimal-bootstrap.md).
