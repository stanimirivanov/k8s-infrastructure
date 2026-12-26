# Provider and qualification API reference

## TL;DR

- Select the [reviewed source](harness.md#source-selection-and-recovery) before using installed or checkout APIs.
- Run [capability checks](testing.md#capability-checks) with fixtures. Use [operator runbooks](../README.md#operator-runbooks) for live actions.
- Keep the [caller inventory](scripts-refactor.md#retained-families-and-exit-checks) when changing compatibility names.

## Disposable release inputs

For [explicit staging](../isolated-local-consumers.md#stage-release-inputs),
`isolated.stage_disposable` binds the selection and exact checkout declarations
and holds the target lock. The CLI supplies `assets.stage_releases` to verify
publisher evidence and publish one complete set via the existing bounded
transport. `records.ReleaseStore` checks private custody, size and SHA-256
on every read. Creation checks completeness before reservation. Network
and database callers reuse only source bytes, then validate, render and
observe the target afresh. An absent opt-in directory keeps online behavior.
See the [transfer and refusal tests](../../tests/test_disposable_staging.py).

## Disposable selection

The installed CLI calls `isolated.preview_disposable(path, capacity.policy)`
with the [version 1 input](../../README.md#preview-a-disposable-selection).
It reads up to 4096 bytes through the private record reader and checks
the local owner and kind configuration when present. It returns the checkout
creation or health preview plus `localOwner`, or raises `ValueError` on
invalid input or ambiguous state. No execution adapter is bound.

The wheel carries the reviewed network image literal because it cannot
import the compatibility launcher's pinned declaration. The [parity test](../../tests/test_disposable_preview.py)
compares the complete preview with the checkout YAML and launcher. Review
both pins together on replacement. [Installed replay](../../harness/tests/installed_cli.py)
checks independent processes outside the checkout. The [inventory](../../harness/manifest.toml)
separates in-package previews from registered operations forwarded to the
explicit provider checkout.

The installed entry point composes `isolated.preflight_disposable` with
bounded commands and the existing loopback check. The argument parser
remains independent of native adapters. The [preflight](../isolated-local-consumers.md#check-a-new-laptop-target)
reads the same selection and an explicit checkout. It returns safe findings
and required inputs. Invalid selections raise `ValueError` before probes.
Review the declaration hashes with changes to Cilium values or network and
database release files. They bind the wheel to checkout inputs. They cannot
verify upstream bytes or replace publisher checks. [Fixture tests](../../tests/test_disposable_preflight.py)
compare the installed report with the checks repeated before creation.

## Controller and host interfaces

### Minimal-demo Argo

The [provider](../../src/k8s_infrastructure_provider/minimal_argo/__init__.py)
exports `required_images()` for worker staging and `documents_for(delegation)`
for the delegated renderer. `Fence` reads back the selected policies and
probes admission. `Lifecycle.operate` binds one target, delegation, action
and timeout to the checkout lock, Kubernetes client and private receipt.
`Command.main(argv)` selects preview or confirmed execution and delegates
measured cycles to the coordinator. It returns 1 for refused or incomplete
operations. The `compat` namespace preserves historical checkout imports.

The [cycle coordinator](../../src/k8s_infrastructure_qualification/argo_cycle/__init__.py)
exports `Cycle`. The [checkout binding](../../scripts/providers/local_kind/minimal_demo/argo/cycle.py)
supplies the selected provider, deadlines, receipt readers and image checks.
`Cycle.main(args)` consumes the parsed `cycle` arguments, prints a JSON
preview by default and returns 1 for refused or incomplete cycles. Execution
requires the matching target and preview digest plus separate suspend and
resume approvals. It holds the target lock through the final checkpoint.
A failed attempt keeps its private journal and any peak data already written.
Check `requiresLifecycleInspection` before recovery. Never infer restoration
from a worker exit alone.

The [qualification API](../../src/k8s_infrastructure_qualification/minimal_argo/__init__.py)
uses `Evidence` to validate the private JSONL window and native counters.
`Qualification.qualify` requires the same restored Pods and initializer
identities before and after assessment. It refuses to overwrite different
evidence for the same window. Neither a running controller nor a qualified
window establishes installed acceptance. See the [operator procedure](../minimal-argo-lifecycle.md).

### Argo Workflows

The [installed operator](../../src/k8s_infrastructure_provider/argo_workflows/__init__.py)
uses `Workflows(provider, kind).main(argv)` with the selected provider root
and its kind adapter. It reads the pinned release and namespace under
`clusters/local-kind/perfeng-local/addons/argo-workflows/`. Validation and
previews stay offline. Health calls the selected host without fetching.
Only bootstrap with `--execute` can apply. The CLI returns 1 for refused
inputs and 0 on success.

### Resource metrics

The [provider API](../../src/k8s_infrastructure_provider/resource_metrics/__init__.py)
binds `Metrics(provider, kind).main(argv)` to the selected kind identity,
context checks and private-stdin runner. It returns the command status.
`verify_chart(provider)` reads the selected checkout's release record,
synthetic values and chart, runs Helm lint and template and returns the
verified objects. It never deploys them. The `compat` namespace exists only
for the four historical modules and their fixtures. Retire those bindings
after the [Perfeng replay](provider-consumer-pin-qualification.md#metrics-preview)
and caller audit in #305.

### Physical host admission

The [installed API](../../src/k8s_infrastructure_provider/host_admission/__init__.py)
uses `validate` and `evaluate` for offline decisions. Callers supply the
current boot ID and epoch time. `observe` and `host_id` are explicit Linux
reads. `main` preserves the CLI status and JSON receipt. `source_digest`
identifies the admission tooling. The core wheel can report boot identity.
Install the `host-admission` extra to evaluate requests. Missing validators
or schema data refuse admission with `missing-prerequisite`.

## Registered lifecycle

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
| `plan_destroy` | Under the target lock, require a disposable declaration and registered UID, then save an encrypted plan and return its private review path. Only planning may create a key. Refuse encrypted files above 2 MiB (2,097,152 encoded bytes) before native inspection or review. |
| `destroy` | Require the saved path and a separate digest, approver and UTC time. Apply the same 2 MiB bound before copying and verify the private snapshot against that digest. Return the retired registration path only after a confirmed deletion, empty state and node absence. A pending attempt without confirmation requires Operations recovery. |
| `locked_target` | Python lifecycle callers hold this context across evidence and cleanup. Re-read the selected binding after the 15-second lock wait. Bash still owns FD 9 for Bash operations. |
| `observe_daemon`, `config_identity`, `live_uid` | Check the selected Unix endpoint, project the minified client identity and read the UID only after comparing both projections with state. Supply the original UID after first observation. |
| `read_receipt`, `write_receipt` | Read one private JSON object or replace exact private bytes under the caller's lock. The destroy key is opaque. Flush the file and parent directory before success. |
| `Refusal` | Safe policy diagnostics. The worker withholds raw parse errors, subprocess output and private contents. |

The [cluster tree policy](engineering-standards.md#declarative-cluster-tree)
freezes the remaining adapters. The launcher holds FD 9 through database and CNI prerequisites,
the registered bootstrap worker and runtime cleanup. The installed
`bootstrap --provider CHECKOUT TARGET ENVIRONMENT` command enters the same
launcher. Replay the [registered gate](registered-kind-lifecycle.md#run-the-offline-gate)
and `make kind-baseline-argo-check` with staged inputs after a pin change.

## Installed asset contract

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
storage reference and the detached CNPG signature. Helm chart rendering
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
| `scripts/capabilities/network/assets.py`, `scripts/network_assets.py` | `GATEWAY_CRDS`, `NETWORK_MAX_BYTES`, `network_worker_output`, `write_network_worker` cover the old inventory, limit and private-file exchange for the [network adapter](../../src/k8s_infrastructure_provider/network/_assets.py). The size constant remains for prior imports. |
| `scripts/capabilities/database/assets.py`, `scripts/database_assets.py` | `database_worker_output` and `write_database_worker` preserve the JSON exchange for the [database adapter](../../src/k8s_infrastructure_provider/database/_assets.py). Both worker families share `read_release_declaration` and `worker_entry` until both migrate. |
| Database assets and `scripts/capabilities/delegated_argo/config.py` | `MANIFEST_MAX_BYTES` supplies the existing limit for the checkout selectors. |
| Provider [runtime diagnostics](../../src/k8s_infrastructure_provider/runtime/_diagnostics.py) | `assets.compat.AssetWorkerError` carries supervised failures while checkout workers still run. |
| `scripts/providers/local_kind/minimal_demo/bootstrap.py` | `sources.source_paths` discovers workload code and package data. The old asset tuple remains for compatibility only. |

Both parent worker calls require a reviewed checkout root with its original
launcher and source packages. A missing launcher raises `FileNotFoundError`
before process creation. The wheel excludes `scripts/`. Preserve the source
revision for existing receipts and use a fresh request for a changed digest.

## Shared Kubernetes and command operations

Import `reference`, `contains`, `fingerprint`, `quantity` and `Kubectl` from
`k8s_infrastructure_provider`. Object comparison and [exact resource
accounting](dependency-policy.md#local-accounting-and-readiness) need no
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
bootstrap callers. It drains both pipes while writing private input. Each
command may emit **16 MiB stdout** and **256 KiB stderr**, inclusive.
There are no caller exceptions. These byte limits precede UTF-8 decoding
and exclude stdin, temporary copies and parsed objects. They do not bound
total memory. Use `checked_output` for a single caller-budgeted stream
with file input or private tracing.

[Offline probes for #470](https://github.com/stanimirivanov/k8s-infrastructure/issues/470#issuecomment-8023358915)
measured 1,154 bytes for two nodes, up to 327 for inspect and 6,391 for a
synthetic kubeconfig. A separate local Kustomize comparison emitted
2,102,194 bytes for 64 ConfigMaps, leaving almost eightfold stdout
headroom. The largest synthetic denial was 173 bytes. The stderr allowance
leaves room for over 1,500 such warnings without matching the data budget.
Live sizes can differ. Independent asset and harness readers retain their
own limits.

Cancellation and the monotonic deadline are checked between pipe turns
and through final wait. A detected excess stops the owned group before
exit or denial classification, even for valid JSON followed by extra bytes.
It raises `CommandFailure` without exit code, denial, payload or completion.
Within budget, watchdog timeouts precede ordinary exit classification.
Only successful stdout is decoded. See [recovery](../isolated-local-consumers.md#failure-and-recovery).

`runtime.kubectl_denial`
preserves the classified denial import used by minimal delegation.
`perfeng.compat` retains state and node checks for `scripts/local_kind.py`.
`scripts/runtime/`,
`scripts/process_tree.py`, `scripts/bootstrap_failure.py` and
`scripts/kubernetes.py` preserve prior imports for bootstrap, asset and
qualification callers. Audit remaining pins and imports in #305 before
removing these adapters. No consumer pin changes automatically.

## Registered native audit

The installed `k8s_infrastructure_qualification.registered_audit` package
owns the neutral Job witness. `audit_scope` validates the policy object and
`approved_scope` reads its private bytes and returns the same `AuditScope`
with their digest. `verify_capture` projects a bounded JSONL slice against
that scope and a live Job UID without calling Kubernetes. Invalid stages,
identities or windows raise `ValueError` without including event bodies.

Every [audit event](https://kubernetes.io/docs/reference/config-api/apiserver-audit.v1/)
must have a known [stage](https://kubernetes.io/docs/tasks/debug/debug-cluster/audit/)
and a stage time at or after request receipt, even outside the windows.
`RequestReceived` carries no response status. Require an object with an
integer `responseStatus.code` for `ResponseStarted` (long-running requests),
`ResponseComplete` and `Panic`. Reject repeated stages for the same audit ID.

Count independent owner and controller IDs once by request receipt time,
including either window boundary. A slice can contain only the start or
end of such a request. Its outcome need not match a witness code.
Only a matching `RequestReceived` and `ResponseComplete` pair proves
the Job create (201), each denied control (403) or each read (200).

Under the registered lock, `NativeSource` uses the caller's bounded Docker
and Kubernetes operations and private writer. `Witness.qualify` returns the
redacted receipt after UID-bound cleanup. `collect` checks the retained
proof before copying the private slice. Keep the existing kubectl client,
namespace identity check, RoleBinding builder and atomic registered writer.
See [audit custody](../registered-kind-targets.md#audit-scope-and-custody).

`scripts/providers/local_kind/registered_audit.py` binds those adapters for
`registered_qualification.py` and exposes the reviewed source and `compat`
aliases used by `minimal_demo/delegation/withdrawal_audit.py`. Retire the shim and compatibility exports
only after both callers migrate and their archived routes pass replay (#305).

## OpenTofu pilot

`k8s_infrastructure_provider.pilot.main` takes the historical arguments,
reviewed provider root, checkout Argo CD adapter and bounded command runner.
It returns the original status and selects the target and lock internally.
`pilot.Argo` describes the selected overlay and namespace operations.
The pilot uses `argo_cd.Controllers` directly for inventory and waits.
`pilot.compat` keeps the historical Python imports. The pilot and profile
transition share the original journal encoding, digest and directory sync
via `runtime.records`. Registered plans have a different resource, backend
and approval contract. The import gate keeps both lifecycles independent.

## Configuration

`make configuration-check` validates the Perfeng profile, all isolated
budgets and node images, Cilium values and pins, database releases, and
the coordinated Argo CD and Workflows selections. The installed
`k8s_infrastructure_provider.configuration.validate(root, node_image=pin)`
reads declarations from the supplied provider root and returns the summary.
Use the reviewed node image from the same revision's `scripts/local_kind.py`.
A disagreement raises `ValueError` before any success output. The check
does not fetch manifests, run external tools or contact a cluster.

## Asset transport and failures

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

Check [remaining callers](scripts-refactor.md#retained-families-and-exit-checks)
before retirement. The [shared runtime](#shared-kubernetes-and-command-operations)
forwards asset errors to the asset classifier.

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
