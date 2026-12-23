# Provider compatibility inventory

## TL;DR

- Follow the [migration policy](engineering-standards.md#python-migration) for implementation choices.
- Use the [live inventory](#operator-inventory) and check each family before retiring a route.
- The [Q1–Q21 history](../evaluations/scripts-refactor.md) preserves the old checkout decisions and measured counts.

## Operator inventory

After bootstrap run
`REFACTOR_BASE=origin/main uv run --locked --offline --no-sync python -m harness check script-sprawl`.
It includes unignored changes. Compare the output with the [registry](../../harness/manifest.toml)
and [historical report](../evaluations/scripts-refactor.md#operator-inventory-comparison).
Count commands and imports separately from the distinct implementations
they reach. Review [workflow changes](ci-recovery.md#restore-a-workflow-step)
independently.

Shell fences default to active except in the [legacy pilot](../local-kind-opentofu.md).
Use `sh operation` for an active override, `sh archived` for a historical
replay and `sh example` only for inert illustrations. Review active and
archived blocks in order, including language and role. Prose edits leave
their digest unchanged.

### Checkout command arguments

Use the full option name, once, as `--name VALUE` or `--name=VALUE`.
Supply non-empty values. Each route below takes one action and at most
one bare `--execute`. It grants no confirmation by itself. A confirmation
for another action, an abbreviated name or a repeated singleton now
exits 2 before dispatch, even if both values match. Remove duplicated
wrapper arguments and check the target before retrying. Keep the existing
action-specific checks for required inputs, matching identities and receipts.
Asset checks may transfer bytes even without execution. See each runbook
before invoking a command.

Each row names a `scripts.` module. **Target** expands to `--consumer`,
`--docker-context`, `--state-root` and `--https-port`. The table lists
accepted names across actions, not a set of required inputs. There are no
long-option aliases. Only `-h` and `--help` are equivalent.

| Module | Value options besides confirmation | Additional confirmation on execution |
| --- | --- | --- |
| `argocd` | `--state-root`, `--expected-cluster-uid` | No confirmation flag. Bootstrap checks the approved UID when supplied. |
| `consumer_capacity` | Target, `--profile` | None |
| `consumer_transition` | Target, `--successor-profile`, `--request` | apply and recover require `--confirm-quiesced` with the cluster name |
| `consumer_transition_drill` | Target, `--successor-profile`, `--checkpoint`, `--request` | interrupt requires `--confirm-quiesced` with the cluster name |
| `delegated_argo` | Target, `--profile`, `--delegation` | remove requires `--confirm-remove <cluster>/argo` |
| `host_admission_cli` | `--request`, `--observation`, `--host-id` | None |
| `iac_pilot` | `--profile`, `--plan-sha256`, `--expected-cluster-uid` | Preserve saved plan and UID checks. The default profile remains pilot. |
| `local_kind` | `--state-root` | down requires `--confirm-delete perfeng-local` |
| `minimal_argo` | Target, `--delegation`, `--timeout-seconds`, `--request`, `--host-id`, `--peak-receipt`, `--staging-receipt`, `--cycle-digest`, `--duration-seconds`, `--interval-seconds`, `--approval-seconds` | All live actions require `--confirm-target` with the cluster name |
| `minimal_bootstrap` | Target, `--request`, `--host-id`, `--selection`, `--provider-checkout`, `--phase`, `--inventory`, `--inventory-digest` | down requires `--confirm-delete` with the cluster name |
| `minimal_delegation` | Target, `--registered-cluster`, `--operation`, `--request`, `--host-id` | configure, health, qualify and withdraw on owned targets require `--confirm-target` with the cluster name. Job rendering stays offline. |
| `resource_metrics` | `--state-root`, `--namespace`, `--request`, `--node` | enable-serving, approve and serving-tls require `--confirm perfeng-local` |
| `resource_peaks` | Target, `--request`, `--host-id`, `--duration-seconds`, `--interval-seconds`, `--receipt` | collect requires `--confirm-target` with the cluster name |
| `workflows` | `--state-root` | None |

Only the two preparation inputs `--selection` and `--provider-checkout`
accumulate in order. Preparation still requires exactly one of each and
returns its existing configuration refusal for duplicates. The historical
rehearsal keeps its execution Namespace. Its parser now refuses repeated
profiles just as installed preview does. [Fixed fixtures](../../harness/tests/test_checkout_arguments.py)
exercise the production parsers independently of Markdown.

Before updating a wrapper, check [pinned callers](../../harness/manifest.toml).
Perfeng at provider `59b1754` uses local kind, Argo CD and metrics.
FleetIQ uses delegated Argo at `41c558a` and minimal delegation at
`db9f01b`. Keep those archives intact. Apply the spelling changes only
when adopting a newer provider and replay the selected archive first.

### Generate caller evidence

Run `uv run --locked --offline --no-sync python -m harness adapters` in a
full clone. Keep JSON output outside the checkout. Exit 0 means the routes
match the registry, 1 flags added, removed, changed or ambiguous routes
and 2 means evidence is incomplete. Restore the reviewed Git objects
before relying on a comparison. No consumer checkout or credentials are needed.

Read `comparison.reclassified` alongside `surface` and `files`. The
[41 import-only aliases](../evaluations/scripts-refactor.md#import-only-compatibility-inventory)
belong to `3d52b381`. Later conversions of implementations into wrappers
change that count even with no path additions. Runnable wrappers include
workers. Module aliases can also be commands. Object forwarding can reach
multiple implementations. Count distinct direct targets separately.
For Python functions under `scripts/` and `src/` and active Markdown shell
blocks, the comparison cancels identical units in place, then pairs exact
moves once across files. It compares function syntax trees and block text.
A rewrite counts as one removal and one addition. Review the diff before
claiming a behavior or manual step disappeared.

Use `routes` to distinguish public instructions, runtime imports and
commands, test fixtures including string mocks, and plain mentions.
These are static references. Review `computed` expressions manually.
The reviewed consumer sources and entry points in `adapters.pins` seed
a shortest import or invocation chain through each archived provider.
They establish historical reachability only. For example,
`delegated_argo_schema` has historical callers. The
[module identity test](../../tests/test_provider_compatibility.py)
alone cannot establish current operational use. Unknown use never
justifies retirement.

For #305 review one `policy.families` entry per change. Confirm the
owner, migrate each caller to its route's replacement, replay the family
exit test and applicable archived pins, and use the recorded rollback
if compatibility fails. The report neither retires routes nor emits
deprecation warnings.

### Retained families and exit checks

| Owner and family | Caller and standard alternative | Reason to retain and migration check |
|:--|:--|:--|
| Harness, Make and hooks | Contributors and CI use Make, uv and native Git hooks | Keep locked offline dispatch and the `docs` alias until stage tests and caller search prove parity. Check `harness.tests.test_stages`. |
| Packaging and engineering workers | Build backend, CI and unittest use setuptools, JSON Schema and native test discovery | Keep package discovery, reviewed declarations and historical test entry points until wheel, declaration and discovery fixtures cover their replacements. |
| Registered kind, Just and shell libraries | Operators use Just, Bash, OpenTofu and kubectl | Preserve operator behavior and pinned replay. The [declarative cluster rule](engineering-standards.md#declarative-cluster-tree) freezes the five remaining files for retirement. Create, verification and encrypted teardown use the registered package. Retire the two remaining libraries with their callers, move dispatch out in #326 and remove the exceptions in #327. Replay `make kind-plan-check`. |
| Provider lifecycle, capacity, recovery and metrics | Consumer archives and operators use kind, Docker, Helm and kubectl | Preserve selected profile, local limits, private state and recovery receipts. Require the [archive replay](provider-consumer-pin-qualification.md) and existing profile fixtures before switching callers. |
| Capability and qualification commands | Network, database, Argo and storage callers use Helm, Kustomize, Kubernetes Jobs and the packaged asset API | Keep release selection, deadlines, UID checks and failure evidence. Require installed and staged success and refusal tests in [the migration gate](testing.md#verify-a-python-migration). |
| Import forwarding | Consumers and historical tests can import canonical modules directly | Retain shared module state and documented imports until the [current caller report](#generate-caller-evidence) and archive replay permit retirement under #305. |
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
  cycle. Retire this binding when command composition supplies the selected
  preparation operations directly and pinned imports pass replay (#305).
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
  identity checks. Retire them when the cycle can bind the same staging
  operations directly and pinned command replay passes (#305).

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

### Minimal-demo Argo lifecycle

The [provider](../../src/k8s_infrastructure_provider/minimal_argo/__init__.py)
uses the delegated renderer and its security checks. Kubernetes supplies
CRD establishment, admission dry runs and conditional JSON Patch. The
provider records the prior replicas, verifies controller and fence UIDs,
and admits one startup at a time against the worker budget. The separate
[qualification package](../../src/k8s_infrastructure_qualification/minimal_argo/__init__.py)
compares those observations with the bounded peak receipt.

The [checkout adapters](../../scripts/providers/local_kind/minimal_demo/argo/cli.py)
preserve `scripts.minimal_argo*` and the grouped imports. The measured child
wraps receipt loading and dispatch to recheck the approved attempt under
lock. The [cycle adapter](../../scripts/providers/local_kind/minimal_demo/argo/cycle.py)
passes the selected provider to the [packaged coordinator](../../src/k8s_infrastructure_qualification/argo_cycle/__init__.py).
Git and Python supply archive extraction, isolated startup, process groups
and file locking. The coordinator checks the dependency lock and artifact,
supervises the collector during approval, and requires one durable opening
sample and two samples starting strictly after restoration. Keep late-bound
receipt checks while the original pinned commands own their lifecycle locks.
The manifest and fence aliases also serve controller fixtures and delegation checks.
Retire aliases after command composition moves in #297 and #305 confirms
archive and wheel compatibility. Image staging and delegated rendering
already use the package directly.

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
  one selected provider. Retire the Argo bindings and command when the
  cycle and pinned archive callers pass direct package replay (#305).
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
target-scoped kubectl, readiness deadlines and packaged lifecycle fence.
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
