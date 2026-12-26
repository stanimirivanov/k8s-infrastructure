# Operate a registered kind target

- Status: [Implemented](../README.md#status). Require live receipts for the exact registration and revision.

## TL;DR

- Commit one declaration in the environment repository and reference its
  reviewed infrastructure pin.
- Operations uses a private registry shared by all kind targets on the Docker
  daemon. [Choose a route](#use-just) and register before making a plan.
- Save a private creation plan from the selected clean environment checkout. Obtain
  separate approval for its exact absolute path and SHA-256 before applying it.
- Use `verify` to finish identity registration, check baseline readiness, and
  record a zero-change repeat plan after OpenTofu confirms apply. All
  routes accept the same plans and receipts.
- Reconcile the pinned Argo CD overlay with `bootstrap`. For reviewed disposable
  targets, save and approve a separate encrypted plan before `destroy`.
- Use the baseline qualification procedure for DNS, storage, repeat bootstrap
  and verified teardown. Select the Perfeng checkout profile for the three-node
  Cilium and Gateway topology. The recovery profile adds Retain storage,
  Workflows and scoped native audit evidence.
- Use the [reviewed legacy revision](https://github.com/stanimirivanov/k8s-infrastructure/tree/86ddee734de4903136459f7c6369d3610c1f7242)
  and its [runbook](https://github.com/stanimirivanov/k8s-infrastructure/blob/86ddee734de4903136459f7c6369d3610c1f7242/docs/local-kind-opentofu.md)
  for existing targets until their individual cutovers are reviewed.

## Declare a target

The environment owns the declaration and can share a provider pin among its
targets. Commit one JSON object per file, such as `targets/sandbox.json`.
The provider checkout supplies the [version 1 declaration schema](../clusters/local-kind/registered-kind/declaration-v1.schema.json)
for all three profiles. Existing declarations select their profile through
`profile`. Before it can read the provider pin, the launcher uses the
validator and schema from its own checkout. Restore missing files from
that revision and run `make bootstrap` there for missing dependencies.
An installed provider elsewhere cannot replace either input. Schema
references resolve locally, so the same schema works in offline editors and
consumer checks. Registration also enforces audit and reserved identity
relationships, the disposable policy, and the reviewed source pin.

```json
{
  "profile": "kind-baseline",
  "clusterName": "stargazer-sandbox",
  "disposable": true,
  "providerPin": "deployments/infrastructure.json"
}
```

The provider pin is tracked in the same environment checkout. Its
`schemaVersion` is `1`, its `source.repository` is
`https://github.com/stanimirivanov/k8s-infrastructure.git`, and its
`source.revision` is the full reviewed commit ID. Existing pins can retain
their other fields. Obtain the exact commit locally in the infrastructure
checkout before operating. The baseline profile defines one control-plane node,
one worker, a loopback API endpoint, OpenTofu 1.13.10, kind provider 0.0.4,
and the pinned Kubernetes v1.35.0 node image. The only target-specific
settings are the cluster name and whether the environment declares the target
disposable. Use a lowercase cluster name of at most 49 characters, beginning
with a letter and ending with a letter or digit.

This procedure requires a pin whose baseline root uses `main.tf` and the
dependency lock. A pin with additional root OpenTofu or Terraform
configuration, including overrides and automatically loaded variable files,
requires a reviewed profile change.

## Reserve the target

On the Operations host, use Bash, Git, Docker, jq, GNU coreutils, and flock.
Prepare the provider checkout with its declared Python 3.12 and uv 0.12.5.
Run `make bootstrap` from the provider checkout before the first registration
and after switching to a revision with a different lock. Use the default
`.venv` in that checkout. Bootstrap installs the locked JSON Schema validator
and its reference resolver. The launcher runs validation locally and makes
no dependency downloads.

Prepare an absolute, canonical directory with mode `0700` and export its path
as `KIND_REGISTRATIONS`. All kind targets sharing a Docker daemon must use
this one Operations-owned registry. Choose an explicit lowercase
`owner/target` key such as `stargazer/sandbox` and keep the reviewed
environment checkout at a stable path. Put the candidate and dedicated paths
outside both checkouts and the registry, in private mode-`0700` directories.

Prepare a private mode-`0600` candidate with the target key, declaration
locator, explicit local Docker socket, and dedicated absolute paths.

```json
{
  "target": "stargazer/sandbox",
  "declaration": "targets/sandbox.json",
  "dockerHost": "unix:///var/run/docker.sock",
  "state": "/srv/operations/stargazer/sandbox/cluster.tfstate",
  "lock": "/srv/operations/stargazer/sandbox/operation.lock",
  "kubeconfig": "/srv/operations/stargazer/sandbox/kubeconfig"
}
```

Set `ENVIRONMENT` and `CANDIDATE` to the absolute paths to the chosen
checkout root and candidate. Set `PROVIDER_CHECKOUT` to the absolute path of
the infrastructure checkout root that contains the reviewed provider commit and
the Bash launcher. You can invoke the launcher from any working directory.

```bash
REGISTERED_KIND="$PROVIDER_CHECKOUT/clusters/local-kind/registered-kind/run.sh"
bash "$REGISTERED_KIND" register stargazer/sandbox "$ENVIRONMENT" "$CANDIDATE"
```

With the operator command installed, the equivalent invocation is
`k8s-infrastructure register --provider "$PROVIDER_CHECKOUT" stargazer/sandbox "$ENVIRONMENT" "$CANDIDATE"`.
Choose one route. All three routes use the selected checkout's launcher,
Python environment and package. Registration is an explicit host operation.
It reserves names and paths without creating a cluster.

The operation checks the reviewed declaration and local provider pin, reads the
daemon ID from the selected Docker socket, and publishes
`$KIND_REGISTRATIONS/stargazer/sandbox.json` under the registry lock. The
registration records the checkout location, name, daemon ID, context, and
canonical paths. Repeating the same registration returns the existing file
without rewriting its UID. If a lock is still busy after 15 seconds, let the
current operation finish and retry. Never remove lock files. If a write is
interrupted, inspect the published file and any private sibling before
retrying with the original inputs. Do not copy a temporary file into place.
A conflict calls for reviewing the existing reservation and the candidate with
Operations before proceeding. An invalid declaration identifies the field
without printing its value. Update and review the environment commit before
retrying. If the launcher reports a missing validator, prepare the provider
environment with the bootstrap step above.

Run `bash "$REGISTERED_KIND" --help` to list the lifecycle commands and their
arguments, even before configuring the registry.

## Save a plan for review

Install the pinned OpenTofu and use the [qualified provider archive and
filesystem mirror](kind-iac-rehearsal.md#setup). Export `KIND_PROVIDER_MIRROR`
as the canonical absolute path to the mirror directory. Each attempt writes a
private CLI configuration that installs only the locked kind provider from
that mirror. The target lock stays held while the procedure checks the
registration, verifies the daemon, stages the inputs, and saves the plan.
Creation requires a reservation without a UID and vacancy of the registered
state, kubeconfig, backend sidecars, exact kind cluster label, and all node
container names for the selected profile. Once a UID is registered, use `verify` with the applied plan.
OpenTofu embeds prior state in a saved plan, and the kind state holds kubeconfig
credentials. Verification runs a repeat plan without writing a saved plan.

```bash
bash "$REGISTERED_KIND" plan stargazer/sandbox "$ENVIRONMENT"
```

The installed equivalent is
`k8s-infrastructure plan --provider "$PROVIDER_CHECKOUT" stargazer/sandbox "$ENVIRONMENT"`.
This is a host-observing planning operation. It requires the existing
registration, a clean environment checkout at the reviewed HEAD, the
selected provider checkout with the exact pinned commit locally available,
its bootstrapped `.venv`, the registered Docker daemon and the pinned
OpenTofu mirror. It reads
Docker and the dedicated local backend and writes private plan artifacts.
It does not create or change the managed cluster. For offline input review,
check the declaration against the local version 1 schema and review the
pin and configuration files. The installed top-level `preview` command
describes historical rehearsals only. Registered targets have no equivalent
offline preview command or offline saved-plan route.

The operation prints the private `REVIEW.md` path in
`$KIND_REGISTRATIONS/.plans/<owner>/<target>/plan.*`. Read `plan.txt` and the
review record together. The reviewed inputs are saved alongside
`registration.json` and `binding.json`. The latter binds both reviewed
commits plus the declaration, pin and registration digests. The saved
OpenTofu binary plan carries the SHA-256 of `binding.json`. In that directory,
`sha256sum -c SHA256SUMS` verifies the exact `saved.tfplan` bytes.

Keep the attempt in private Operations storage while review or an approved
apply needs it. After rejection, supersession, or completion of the approved
operation, have Operations confirm that the plan is no longer needed, hold the
registered target lock, and delete the exact `plan.*` attempt directory
identified by `REVIEW.md`. Use the printed private diagnostics path for a
failed attempt once diagnosis is complete. Retain only the required non-secret
review or diagnostic evidence in Operations storage and keep plan contents out
of Git and shared logs.

## Apply the exact approved plan and verify readiness

The approver reviews `REVIEW.md` and `plan.txt` and approves the absolute
`saved.tfplan` path and its SHA-256. Capture the approver name and UTC time
from the approval record. Set `PLAN`, `PLAN_SHA256`, `APPROVER`, and
`APPROVAL_UTC` to those values. Use the pinned kind and kubectl tools from the
[rehearsal setup](kind-iac-rehearsal.md#setup). The provider uses Python's
ZIP reader to check the embedded module and dependency lock.

With the installed CLI, use
`k8s-infrastructure apply --provider "$PROVIDER_CHECKOUT" stargazer/sandbox "$PLAN" "$PLAN_SHA256" "$APPROVER" "$APPROVAL_UTC"`.
After a confirmed apply, use
`k8s-infrastructure verify --provider "$PROVIDER_CHECKOUT" stargazer/sandbox "$PLAN"`.
Choose one route per operation. An interrupted apply without `applied.json`
needs explicit Operations recovery.

```bash
bash "$REGISTERED_KIND" apply stargazer/sandbox "$PLAN" "$PLAN_SHA256" "$APPROVER" "$APPROVAL_UTC"
```

The apply procedure holds the target lock while checking the plan bytes,
reviewed commit snapshots, registration, daemon, and state paths. It checks
the plan archive's embedded module and provider lock against the reviewed
provider snapshot. The approved plan must use the locked provider with the
registered Docker socket and a loopback API endpoint. The pinned OpenTofu
1.13.10 `graph` command checks the saved plan against the current backend
state. The procedure reads the native JSON trace in memory and matches the
exact read, write, and backup paths. It checks the daemon and target vacancy
after that graph check, before recording the apply attempt. OpenTofu receives
the exact state paths explicitly and uses a fresh private directory for its
scratch kubeconfig. Plans from the initial registered-target planning procedure
remain compatible. The original reviewed commits must still be available in
the local checkouts. Resumed verification checks the state digest in the
successful apply receipt.

After OpenTofu confirms success, the procedure checks that the exact context,
loopback API endpoint, and CA in the Docker-derived kubeconfig match state.
It then installs the private kubeconfig and reads the live `kube-system` UID
through the dedicated path and context. First creation adds that UID to the
registration under the registry lock. Verification requires the registered UID
before and after the repeat plan.

Verification waits for the expected nodes to become Ready and checks that a
refreshed OpenTofu repeat plan reports zero changes. It then records a fresh
node inventory that matches the names and role labels from the saved plan
and shows each expected node as Ready. The separately approved live
qualification covers DNS and PVC read/write. If the identity or verification
phase stops after a confirmed apply, use the same plan.

```bash
bash "$REGISTERED_KIND" verify stargazer/sandbox "$PLAN"
```

## Bootstrap Argo CD from the reviewed provider pin

Review the environment commit, provider revision and the baseline profile's
[Argo CD overlay](../clusters/local-kind/kind-baseline/addons/argocd/kustomization.yaml)
before authorizing bootstrap. An Argo CD-only upgrade can use a reviewed provider
pin and bootstrap by itself. The registered `plan` and `apply` commands cover initial
creation. For prerequisite substrate changes on a target with a registered UID,
have Operations review a separate managed plan with the current owner. Bind the
plan to the registered state and lock, verify the daemon, dedicated kubeconfig
and UID before and after execution, and qualify the new profile before bootstrap.
For a change of owner, follow the separate [substrate cutover](architecture/substrate-capability.md#compatibility-and-first-import)
before switching the operating path. Bootstrap installs the provider's controllers.
The environment owns its Applications and workload credentials.

```bash
bash "$REGISTERED_KIND" bootstrap stargazer/sandbox "$ENVIRONMENT"
```

From the reviewed provider checkout, the pinned Just runner offers the same
operation and prints the same kind of private receipt:

```bash
just bootstrap stargazer/sandbox "$ENVIRONMENT"
```

With the installed CLI, use
`k8s-infrastructure bootstrap --provider "$PROVIDER_CHECKOUT" stargazer/sandbox "$ENVIRONMENT"`.
All three commands reconcile the live target.

The command takes the target lock, checks the registered state and dedicated
kubeconfig, and checks the daemon and the live `kube-system` UID. It stages the
overlay from the exact pinned Git commit. It downloads the commit-pinned
installer with a 2,000,000-byte limit and verifies SHA-256 before one local
Kustomize render. Only the download needs upstream manifest access. The cluster
needs access to the controller images. An absent `argocd` namespace is acceptable.
An existing namespace must have the provider's ownership labels. Before apply,
the command also checks that each existing object in the rendered inventory,
including cluster-scoped objects, has `infra.k8s-infrastructure.io/owner=registered-kind-argocd`.
Review a bootstrap ownership cutover separately for an existing installation with
unlabeled objects. The command applies the checked manifest with the
`k8s-infrastructure` server-side field manager.

The printed `bootstrapped.json` path identifies the private attempt. A successful
attempt has the rendered `argocd.yaml`, `SHA256SUMS`, apply and rollout logs, an
empty `diff.log`, and the final UID in the receipt. A second run produces its
own receipt with the same manifest digest and an empty diff when the pinned
inputs and target remain stable.

If bootstrap stops, keep the attempt directory. Apply and rollout logs record
sanitized outcomes. Raw native output and diff contents can include private
data and are discarded. A failed or nonempty diff, failed rollout, changed
manifest or changed UID prevents a success receipt. Check the target identity,
ownership labels and pin before retrying the same command. A retry creates a
fresh attempt and checks ownership again. Never force conflicts or edit the
previous checksum to resume.

## Configure minimal-demo delegation

After exact-plan verification, the [minimal-demo delegation management procedure](minimal-delegation.md#registered-kind-targets)
uses the same target registration, lock and kubeconfig. For `configure`,
`health`, `withdraw` and `qualify`, run `make bootstrap` in the clean
provider checkout at the reviewed pin. Then run the management command with
`just kind delegation` or the Bash launcher. The launcher stages the reviewed
Python sources and locked project metadata from the pinned commit and uses
the prepared dependency environment offline. Qualification uses a reviewed
disposable target and a provider-owned neutral Job to exercise the observer's
exact-name authorization, UID capture and withdrawal.

On watchdog expiry (exit 124 or 137), inspect the private delegation evidence
path on stderr before retrying. A running child retains the target lock until
it exits or its own watchdog stops it. An operation refusal retains its
separate exit status and diagnostic.

To inspect the execution and projection verdicts for an exact reviewed
attempt, follow the [registered read-only refresh procedure](minimal-delegation.md#registered-read-only-refresh)
using the approved Linux operator identity and Operations handoff.

## Qualify the Perfeng checkout profile

Select `kind-perfeng-checkout` for a new disposable target on the local Linux
amd64 Docker daemon. The reviewed environment declaration selects the exact
Infrastructure commit through its provider pin.

```json
{
  "profile": "kind-perfeng-checkout",
  "clusterName": "perfeng-checkout-sandbox",
  "disposable": true,
  "providerPin": "deployments/infrastructure.json",
  "httpsPort": 18455
}
```

Choose a vacant name and an integer TCP port from 11000 through 29999. The
range sits above the pinned Kubernetes and Cilium node TCP listeners and below
the default NodePort range. Check the selected host port for existing bindings.
[Kubernetes ports and protocols](https://v1-35.docs.kubernetes.io/docs/reference/networking/ports-and-protocols/) ·
[Cilium system requirements](https://docs.cilium.io/en/stable/operations/system_requirements/#firewall-rules)

The dedicated API endpoint binds to loopback. The SUT worker publishes the
single loopback HTTPS port and runs the private Cilium Gateway listener on the
same port. Use that same port in the consumer's HTTPS URL and Gateway listener.
The consumer owns DNS records, Gateway and Route resources, workload policies
and certificates. The registered profile uses the Perfeng workload labels and
the `k8s-infrastructure.io/consumer=perfeng-checkout` placement label.

| Node suffix | `workload` | `perfeng.io/node-type` |
|:--|:--|:--|
| `-control-plane` | `control-plane` | |
| `-worker` | `performance-generator` | `generator` |
| `-worker2` | `sut` | `sut` |

### Observe host readiness

Use the exact local Unix Docker endpoint reviewed in the candidate. Set
`DOCKER_HOST`, `HTTPS_PORT`, and `TARGET_STATE_DIR` to that socket URL, the
declared port, and the private state directory. From the same host and
operator account, record these read-only observations before approving creation.

```bash
docker --host "$DOCKER_HOST" info --format 'daemon={{.ID}} cpu={{.NCPU}} memoryBytes={{.MemTotal}} os={{.OSType}} architecture={{.Architecture}}'
nproc
awk '/^(MemTotal|MemAvailable):/ { print }' /proc/meminfo
docker_root=$(docker --host "$DOCKER_HOST" info --format '{{.DockerRootDir}}')
df -h -- "$docker_root" "$TARGET_STATE_DIR"
df -i -- "$docker_root" "$TARGET_STATE_DIR"
ss -H -ltn "sport = :$HTTPS_PORT"
docker --host "$DOCKER_HOST" ps --format '{{.Ports}}'
sysctl fs.inotify.max_user_instances fs.inotify.max_user_watches
uv run --locked --offline python -c 'from scripts.providers.local_kind.iac_pilot.runtime import Runtime; Runtime.report_inotify_usage()'
```

The Python command uses the existing read-only observer from the bootstrapped
provider checkout. It reports visible inotify file descriptors and inaccessible
process counts for the operator and root UIDs. Visible descriptors are a lower
bound on descriptor references for those UIDs. Shared descriptors and hidden
processes prevent an exact count of inotify instances or watches. Ask the host
owner to repeat the observation with access to the relevant Docker and kubelet
processes when visibility is limited.

- If Docker is inaccessible or reports a different daemon ID, verify the reviewed
  socket and have the host owner restore access to the expected daemon.
- If memory is tight, let concurrent work finish or arrange for its owner to
  release memory. If disk space or inodes are tight, have the owners retire
  confirmed disposable data or expand the affected filesystem.
- If the listener is occupied by a loopback or wildcard socket, a Docker port
  publication or another reservation, select a new reviewed port before creation.
  Docker reserves the binding during apply.
- Treat kubelet inotify exhaustion as a host readiness failure. Ask the host owner
  to identify heavy users and restore headroom.

Rerun the observations after remediation and use registered recovery for any
partial target. Record the observed headroom and three-node rehearsal outcomes
before publishing supported host prerequisites.

### Review, qualify and retire

Run `make kind-perfeng-checkout-check` with the initialized pinned provider.
Use the normal `register` and `plan` procedure. In the private review, expect
one create at `kind_cluster.baseline`, the three nodes above, the loopback
API, Cilium bootstrap settings and one HTTPS mapping on `-worker2`. Stop
for approval of the exact absolute saved plan and SHA-256. After the approved
apply, the registration must contain the live kube-system UID. Nodes may wait
for Cilium before reporting Ready.

Authorize `bootstrap` for the reviewed target and provider pin. Use the clean
pinned checkout, `make bootstrap`, and the documented pinned tools and upstream
assets. It checks the live UID, installs Cilium and Gateway API, and uses the
existing neutral fixtures to check exact placement, Service DNS, allowed
generator-to-SUT traffic and denied direct traffic from an unrelated consumer.
It observes trust and routing through both the host loopback and the SUT's
private Gateway address using the same HTTPS URL. The neutral hostname uses
an explicit resolver mapping in both probes. The Environment owns its Q13
split DNS and installation-specific trust acceptance.

Bootstrap also runs the pinned DNS and standard PVC Jobs, confirms a bound
claim and a write/read pass, and removes successful neutral fixtures by UID.
It then reconciles the pinned Argo CD overlay. Run `verify` with the same create
plan for exact Ready roles and a zero-change repeat plan. Run `bootstrap` a
second time and compare the Argo CD receipt's UID, manifest digest, rollouts
and empty server-side diff.

Retain the private `substrate-qualification.json`, both `bootstrapped.json`
receipts, and `verified.json` with the reviewed pin and readiness and repeat
plan evidence. If qualification stops, the attempt retains `qualification.log`
and reports the directory containing the live phase receipt. The receipt's
`fixtureIdentities` records the names and create-time UIDs of the two network
namespaces, the neutral Gateway, the storage namespace and the PVC as each
create succeeds.

1. With the target lock held for Operations recovery, verify the recorded
   daemon, dedicated kubeconfig and exact context. Check that the live
   `kube-system` UID matches the registration and receipt. Inspect workload,
   Gateway and Job conditions using that same connection.
2. Compare surviving objects with the recorded names and UIDs. If cleanup is
   approved, require matching UID preconditions for each recorded fixture and
   confirm namespace contents before removing the namespace. Preserve any
   ambiguous fixtures, including an object whose create returned without a
   usable receipt or whose UID now differs.
3. Retry `bootstrap` for the same target and provider pin after the unfinished
   phase's fixture names are vacant. It reuses completed phases from the same
   UID and revision. To abandon qualification, retain the receipt, registration
   and state. If the disposable target must be removed, use the separate
   teardown approval.

For teardown, use a distinct approved encrypted destroy plan, verify the live
UID, and retain the retirement and verified absence records. The review
validates a single delete of the checked-out topology, including all three
node roles, labels and the SUT loopback HTTPS mapping. Publish a
sanitized handoff with the exact provider revision, selected profile, HTTPS
port, observed CPU, memory, disk and inotify headroom, and qualification and
teardown outcomes. Keep private plan, state, access and trust material in
Operations custody.

### Opt in to CloudNativePG and retained storage

Use a fresh disposable registration with its own cluster name, HTTPS port, state,
lock and kubeconfig. Add `"databaseCapability": true` to the reviewed
`kind-perfeng-checkout` declaration before registering it. Checkout-439 is
reserved for its existing qualification. Omit the field or set it to `false`
for the original Cilium, standard PVC and Argo CD bootstrap. The reservation
fixes the opt-in for the lifetime of the target.

Review the opt-in locally in the committed declaration and selected Git blobs.
After registration, use the same [host-observing plan command](#save-a-plan-for-review)
and checkout prerequisites as for the ordinary checkout profile, including
the pinned Python 3.12 environment. The database opt-in also requires the
checkout's `src/k8s_infrastructure_provider/database/_pins.py` validator to
be byte-identical to that file in the exact pinned provider commit. A
missing or differing validator refuses the plan before OpenTofu. Use the
reviewed provider checkout with the matching validator and retry.
The plan review links to
`database-capability.json` in the same private directory. Review the asset
versions, URLs and SHA-256 values, immutable workload images, controller
placement and storage settings alongside the saved plan. The review lists
the inherited kind provisioner and helper reference pins separately.
Bootstrap checks the inherited configuration and image tags. The reference
digests identify the reviewed inputs.

Apply records the target identity. To authorize `bootstrap`, retain the original
approved plan directory and apply receipts. Bootstrap matches the current
declaration, provider pin, registered UID and state to those receipts before
any capability changes. Run it from the clean checkout of that provider
revision. After Cilium readiness, it installs the selected database capability.

Before changing shared resources, bootstrap checks the kube-system UID, the
database owner labels and compatibility selection, and whether the provider
resource names or the neutral fixture namespace are already occupied. A fresh
installation uses Kubernetes creates with recorded UIDs. It waits for the
cert-manager, CloudNativePG and Barman Cloud Plugin APIs and deployments, checks
Barman certificates, and exercises the fail-closed CloudNativePG Cluster
webhooks with server-side dry-run. Expect cert-manager on `-control-plane` and
the CloudNativePG and Barman controllers on `-worker2`. This placement keeps
database work off the performance generator.

The `perfeng-checkout-database-qual` namespace contains provider-neutral fixtures.
A single-instance Cluster uses the pinned [CloudNativePG PostgreSQL 17 image][pg17]
on the SUT worker. Qualification verifies the live PostgreSQL major version, a
SQL write and read, and a 1Gi bound claim with the expected PV identity and node
affinity. A second 1Gi claim and mount probe show that its PV becomes Released
when the fixture owner and claim disappear. Qualification creates and records
the replacement claim first. It reserves the exact Released PV for that claim's
UID using API-server tests of the previous claim UID and PV UID. It confirms
the new binding before reading the retained marker.
The successful fixtures and retained bytes stay on the disposable target for
inspection and separately approved whole-target teardown.

`local-retained` is a non-default, node-local ReadWriteOnce class with
`WaitForFirstConsumer`, `Retain` and no volume expansion. The existing `standard`
class remains available. The handoff reports available SUT filesystem bytes,
reservation status and hard quota enforcement separately. The kind filesystem
is shared, PVC requests reserve no capacity, and it has no per-claim hard quota.
Retain preserves bytes through claim deletion. Destroying the target destroys
the backing node storage. Environment owns the application
Cluster, credentials, data, selection of the application PostgreSQL image and any
backup or recovery acceptance. [Database capability](database-and-storage.md)

#### Observe refusals and recover an interrupted bootstrap

- Use the dedicated kubeconfig and exact context for inspection. Compare the
  registered and live kube-system UID. An identity mismatch stops before
  capability installation. A pre-existing database resource or qualification
  namespace stops the fresh path before it changes shared resources.
- For a database apply-evidence refusal, inspect the original `plan.*` attempt
  for `apply-attempted.json`, `applied.json` and `identity-observed.json`. Compare
  the reviewed declaration and provider pin with the saved snapshot. For a new
  provider revision, use a separately reviewed disposable checkout target.
- Exercise a positive and a refusal run on the disposable target. Before the
  first bootstrap, seed a separately approved foreign `local-retained`
  StorageClass. Record only its UID, owner label and specification. Confirm
  bootstrap refuses and preserves that object, and the controller namespaces and
  CRDs remain absent. Remove only the reviewed seed by UID and use the exact same
  target and pin for the positive run.
- Inspect `qualification.log` and the private `substrate-qualification.json` on
  failure. Compare live provider and neutral resources with the recorded
  `fixtureIdentities.database` names and UIDs. The journal includes identities
  observed from successful creates and PV/PVC binding. A failed operation can
  leave partial resources, especially if a create returned no usable response.
  For a rebind refusal, inspect the PV UID, phase and `claimRef.uid`, and the
  journaled replacement claim UID. Preserve the PV and any occupying claim
  while Operations determines ownership.
- A successful database phase can be reused on the same UID and provider
  revision. Repeat bootstrap rechecks provider resource UIDs and ownership and
  refreshes controller Pod identities, placement, webhook admission and SUT
  filesystem capacity. It records the current primary and exact bound fixture
  claim and volume UIDs under `currentFixtureIdentities`. The `postgres` and
  `retention` entries document the original SQL and deletion/rebind proof.
  Refresh refuses changed artifact pins or Deployment UIDs. It compares
  both bound claims and volumes with the original proof and private UID
  journal, including the journaled identity of the deleted claim. It never
  repeats the SQL write or rebind.
  An unfinished database phase with occupied names stops for inspection.
  Preserve ambiguous objects and retained data. Use a
  fresh, separately authorized disposable target or obtain a reviewed cleanup plan
  with UID preconditions and a check for dependent objects before retrying.

For handoff, export the following view of the copied bootstrap qualification
receipt after both substrate and Argo CD bootstrap finish.

```bash
jq -e 'select(.outcome == "qualified")
  | {target, profile, context, providerRevision, httpsPort, databaseCapability,
     database: .capabilities.database}' "$SUBSTRATE_QUALIFICATION"
```

Record the separate identity and ownership refusal observations alongside it.
Keep the full receipt, journals, kubeconfig and OpenTofu plan and state in
Operations custody. The shared view contains public pins, Kubernetes identities,
placement, readiness and retention results.

[pg17]: https://github.com/cloudnative-pg/artifacts/blob/main/image-catalogs/catalog-standard-trixie.yaml

## Qualify a disposable recovery target

Use the separately reviewed `kind-recovery-qualification` profile for a
disposable target that needs Cilium, Gateway, CloudNativePG, Retain storage,
Argo Workflows and Kubernetes API audit evidence. The environment owns its
declaration. Example inputs for a provider-owned neutral qualification are:

```json
{
  "profile": "kind-recovery-qualification",
  "clusterName": "recovery-sandbox",
  "consumer": "qual-recovery",
  "disposable": true,
  "providerPin": "deployments/infrastructure.json",
  "httpsPort": 18453,
  "audit": {
    "namespace": "qualification-audit",
    "jobCreatorNamespace": "qualification-audit",
    "metadataUsers": ["system:serviceaccount:qualification-audit:neutral-reader"]
  }
}
```

Select a free host port up front. It binds only to `127.0.0.1` and maps to the
worker's Gateway listener at port 8443. The registered API remains bound to
loopback. Reserve the consumer placement label, port and audit policy with
the target. A change to these inputs requires a new reviewed reservation and
cluster binding.

For a consumer rehearsal, put its existing `approvedTemplates` list in the
reviewed declaration. The provider includes these names in the Workflows
admission allowlist alongside its neutral probe. The consumer owns the
template definitions and owner action review. Reserve the list before create
so bootstrap and handoff use the same release authority.

Use the same `register`, `plan` and `apply` lifecycle with the exact saved-plan
approval. Review `REVIEW.md`, `plan.txt` and the generated `audit-policy.json`
together. The reviewed policy digest determines the private file that mounts
read-only into the control plane. Apply writes the mount file under the target
lock and records the live UID in `identity-observed.json`. Keep that file
available through retirement. Both Nodes can remain NotReady until Cilium
starts.

Authorize `bootstrap` for the reviewed target and provider pin. Run it from
the clean pinned provider checkout with the locked Python environment from
`make bootstrap`, the pinned tools, and access to the pinned upstream assets
and images. The command checks the dedicated endpoint, daemon and live UID
under the registered target lock. It installs and exercises the pinned
capabilities, withdraws the neutral Gateway's listener, and runs the existing
Argo CD bootstrap. Run `verify` with the original saved plan after bootstrap
to record exact Ready nodes and a zero-change repeat plan.

Retain the private `substrate-qualification.json`, `bootstrapped.json` and
`verified.json` receipts with the exact reviewed provider revision and
registration. The substrate receipt identifies its private evidence directory.
The native witness is retained there as `native-audit.jsonl`, with its SHA-256
and source byte offsets in the receipt. Provider capability proof covers the neutral workload, storage
and native operation path. The environment qualifies its installed writer
fence, OIDC-protected reads, Job recovery and audit correlation separately.
Use the capability receipt's `target` object as one handoff input containing
`registration`, `clusterName` and the live `kubeSystemUid`. Provide the context
and authorized locations of the dedicated kubeconfig and evidence through
private custody. Replacements need their own verified binding.

### Audit scope and custody

The metadata rule captures metadata for each exact authenticated Kubernetes
username in `metadataUsers` across verbs, namespaces, resources and non-resource
endpoints. Include the audit namespace's `neutral-reader` ServiceAccount and
each identity used by the status path. This rule takes precedence even if the
status user belongs to the reviewed launcher group. Keep the creator
namespace's `neutral-creator` ServiceAccount out of the metadata list so its
native Job CREATE produces the required body evidence.
Use separately authenticated credentials for status, owner and controller
operations. The exact identities in the evidence distinguish those roles.

The neutral witness rule captures request and response bodies for native Batch Job
CREATEs in the reviewed rehearsal namespace from the exact ServiceAccount
namespace group. Review who can acquire credentials in that group and who can
create Jobs in the rehearsal namespace. Use that grant and namespace only
for synthetic Jobs. The bootstrap witness requires both reviewed namespaces to
be vacant before it creates the neutral fixtures. Keep credential material out of Job specs, annotations
and inline environment values. The native policy can select the identity and
endpoint while Operations constrains the contents through the reviewed launch
grant and fixture inventory. Requests outside those rules receive level
`None`. See [Kubernetes auditing](https://v1-35.docs.kubernetes.io/docs/tasks/debug/debug-cluster/audit/).

The API server writes JSON lines to
`/var/log/qualification-audit/audit.log` inside the control-plane node, with
blocking-strict delivery and up to four 16 MiB backups. Keep custody with the
authorized Operations witness. Hold the registered target lock and check its
Docker daemon, exact control-plane node ID, dedicated kubeconfig and live
`kube-system` UID before and after collecting the needed interval. Bootstrap retains the verified neutral
interval of up to 1 MiB in private mode-`0700` storage with mode-`0600` files.
To copy the retained witness while the registered target is still live, run
one of the equivalent read-only commands from the same reviewed checkout.

```sh
just kind collect-audit "$TARGET" "$ENVIRONMENT"
bash "$REGISTERED_KIND" collect-audit "$TARGET" "$ENVIRONMENT"
```

The command acquires the target lock and checks the registered target, live
policy and retained snapshot. It checks the recorded control-plane ID and
API-server Pod UID before and after reading the slice. The end offset is
exclusive. The byte count, SHA-256 and projected events must match the
private receipt. Rotation during capture or a read completing after its
end marker invalidates the interval. Later rotation does not require the
original log to remain available. Collection relies on custody of the
original receipt and slice and cannot reconstruct lost evidence.

It prints only the path to the private
`audit-collection.json` receipt. The verified bytes are held alongside it in
`native-audit.jsonl`. Operations retains custody of both files. Keep audit
bodies and Kubernetes authentication data out of routine logs, Git, and
shared artifacts. Collect the required evidence before approved destroy.

For each bounded refresh, preserve timestamps and known audit events bracketing
the request window. Account for all log segments spanning the window, validate
audit IDs and phases, and confirm the API server's audit error counter and
incarnation stayed stable. A gap, error, missing expected read or restart
leaves the interval unqualified. Include out-of-scope resources and authorization
outcomes for the exact status identities when counting requests. A denied or
dry-run mutation is still an attempt. A separate witness checks a successful
non-dry-run Job CREATE using its completed HTTP 201 event and assigned UID.
Keep the raw interval in private custody and use the independent Kubernetes
audit evidence in the environment's correlation.

If [stage or response validation](development/capability-api.md#registered-native-audit)
fails during capture or collection, leave the interval unqualified.
Collection checks the events even when the size and digest match.
Preserve the original private evidence. Check the original target identity
and surviving fixtures before separately authorized recovery.

If bootstrap stops, see the private `qualification.log` in the attempt and
the `substrate-qualification.json` in the qualification evidence directory.
Retry `bootstrap` with the same registration, live UID, provider pin and audit
policy. Completed substrate phases are reused under the target lock. The
first unfinished phase runs again, and Argo CD gets a new attempt. If the
native audit witness stops, cleanup uses the namespaces' captured creation
UIDs. Inspect fixtures that survive an interruption before retrying. Keep the target locked
during additional authorized diagnosis. A confirmed create that bound its UID
remains eligible for a separately approved retirement if a capability cannot
be recovered. The original saved create plan remains the input for resumed
`verify`. If apply stopped after OpenTofu confirmed success
but before recording the UID, use `verify` to finish binding. It can stop at
NotReady until the reviewed bootstrap succeeds. Do not replay `apply`.


### Delegation closure audit

For a fresh disposable recovery qualification target, set
`audit.delegationClosure` to `true` in the reviewed declaration before
registering and planning. Use the same reviewed consumer for delegation.
The audit policy records native Job POST and PATCH request and response
events in the consumer's dedicated synthetic data namespace. Use that
namespace for gated operations on the opted-in profile.
These requests are audited regardless of authenticated user, including
where that user can impersonate the reviewed launcher. The rule precedes
the per-user metadata rule. Keep the two neutral witness namespaces
separate from the consumer's delegation namespaces and keep secrets
out of audited Jobs.

Configure requires a complete native log of up to 1 MiB from the
verified single API-server process. The provider verifies an audited
denial with a different effective identity before arming and checks that
the complete log matches a stable native event count. After cutoff and
grant revocation it checks the count again, verifies an audited native
cutoff denial and correlates request stages through that closing canary.
Operations retains a credential-free projection with the digests of the
native interval and the projection. Preserve the target, original log in
the registered node and private proof files for any unresolved attempt.

After applying and bootstrapping a separately approved disposable
target, run the existing registered qualification command.

```sh
just kind delegation "$TARGET" "$ENVIRONMENT" qualify "$CONSUMER"
```

The qualifier validates and reuses the provider-owned `local-retained`
StorageClass from bootstrap. The `reusedStorageClass` receipt records its
original UID after qualification. A foreign or changed class or an existing
delegation fixture stops the run before fixture creation.

The `launchGate.interruption` evidence includes closure of an unused
window and verifies that replay releases the observer using the same
proof after an interruption between disposition and release. The
`launchGate.definitiveLateDenial` evidence covers a native
post-cutoff submission and closure. The `launchGate.inFlightRetention`
evidence comes from a fresh attempt and an authenticated native request
held open across the cutoff. The qualifier checks that withdrawal
retains observation during the request, then completes the request and
retries after the native cutoff denial. All audited launches require
the unmarked-name denial control. Keep the private receipts and follow
the registered plan-destroy flow when the disposable run ends.

## Save and apply a separate destroy plan

Confirm that the current reviewed declaration marks the target `disposable: true`
and that destroying it may remove all cluster workloads and local volumes.
The registered target must have a verified live UID. Use the private
provider mirror selected for creation.

```bash
bash "$REGISTERED_KIND" plan-destroy stargazer/sandbox "$ENVIRONMENT"
```

With the installed CLI, the equivalent planning command is
`k8s-infrastructure plan-destroy --provider "$PROVIDER_CHECKOUT" stargazer/sandbox "$ENVIRONMENT"`.
Choose one route and stop for review.

Review the single expected `kind_cluster.baseline` deletion in `plan.txt` and
the target, revisions, intent, path, and SHA-256 in `REVIEW.md`. Both files are
in a private `destroy.*` directory, alongside the encrypted `saved.tfplan`.
The destroy binding includes the SHA-256 of the registered state used for
planning. The procedure checks the live identity and backend and saves no
plaintext plan or copy of the prior state. OpenTofu encrypts the plan with a
per-target key held separately under `$KIND_REGISTRATIONS/.destroy-keys/`.
Operations should retain the key privately for as long as it needs to open an
approved plan. The dedicated state, state backup, and kubeconfig stay private
under their registered paths. Review cleanup of those files separately from
node removal and registration retirement.

The complete encrypted file, including JSON and base64 metadata, must
fit in 2 MiB (2,097,152 bytes). This applies to older plans too.

Obtain explicit destroy approval of the target key, absolute `DESTROY_PLAN`
path and exact `DESTROY_SHA256`. Set `DESTROY_APPROVER` and
`DESTROY_APPROVAL_UTC` from that approval. A changed reviewed environment,
state, or plan needs a fresh destroy plan and approval.

```bash
bash "$REGISTERED_KIND" destroy stargazer/sandbox "$DESTROY_PLAN" "$DESTROY_SHA256" "$DESTROY_APPROVER" "$DESTROY_APPROVAL_UTC"
```

The installed equivalent is
`k8s-infrastructure destroy --provider "$PROVIDER_CHECKOUT" stargazer/sandbox "$DESTROY_PLAN" "$DESTROY_SHA256" "$DESTROY_APPROVER" "$DESTROY_APPROVAL_UTC"`.
Use the same route or another supported route for a confirmed retirement retry.
Supply the original approval unchanged. An attempt without a confirmation
requires explicit Operations recovery.

Destroy verifies a private ciphertext snapshot against the exact approved digest.
OpenTofu inspects that snapshot, checks the backend, and applies the deletion after
the target binding, daemon, state digest, and live UID checks. The procedure records
the original approved path and removes the temporary snapshot on exit. The
procedure retires the registration only after checking the empty state and
the absence of the nodes by kind cluster label and exact profile-specific container
names. It prints the path of `retired-registration.json` in the private destroy
attempt, where `destroy-verified.json` retains the evidence. The original create
and bootstrap evidence remains in their attempt directories.

## Use Just

From the provider root run `bash clusters/local-kind/registered-kind/run.sh --help`
for current argument order. Use this launcher directly without Just. To use
Just, install the [pinned binary](local-kind-opentofu.md#install-just-on-linux-amd64)
only. The older plan examples on that page apply to its historical revision.
Run `just --list kind` for current grouped recipes.

Use `just kind COMMAND` with the same arguments as Bash. Rows marked Yes
also support `just COMMAND` and the [installed CLI](../README.md#discover-commands-offline)
as `k8s-infrastructure COMMAND --provider CHECKOUT` followed by those arguments.
Choose one interface for each operation. None adds a preview step.
For the installed route, pass exactly one non-empty `--provider CHECKOUT`
or `--provider=CHECKOUT` after the command and before any `--` separator.
If a wrapper supplies the checkout, omit the second option. Repeating it
now exits 2 before looking up either path.

| Command | Root alias and installed route | Effect |
| --- | --- | --- |
| `register` | Yes | Observe Docker and reserve names and private paths |
| `plan` | Yes | Read live inputs and save a private create plan |
| `apply` | Yes | Apply the exact approved plan and verify |
| `verify` | Yes | Resume verification after a confirmed apply |
| `bootstrap` | Yes | Reconcile the pinned Argo CD installation |
| `qualify-baseline` | No | Exercise DNS and PVCs on a disposable target |
| `collect-audit` | No | Copy bounded qualification evidence |
| `delegation` | No | Manage, qualify or refresh the reviewed delegation |
| `plan-destroy` | Yes | Save a distinct disposable teardown plan |
| `destroy` | Yes | Retire the disposable target with separate exact approval |

To keep the nodes, keep the registration, private state, kubeconfig and
receipts. Omit both teardown commands. After an interruption,
[inspect the pending operation](#recover-a-stopped-operation) before any
retry. Never repeat an uncertain apply or create another registration to
work around a mismatch.

## How it works

All routes use the same Bash launcher. It reads the provider inputs from
the reviewed Git pin and holds the selected lock through the checks and final
evidence writes. When adopting the launcher for an existing target, use an
infrastructure checkout that contains both the launcher and the original
provider commit. Keep the environment pin, saved plan, and receipts. For a
confirmed apply, run `verify` with the original saved plan.

The [developer walkthrough](development/registered-kind-lifecycle.md) maps each
operation to the shared implementation and offline tests.

## Qualify a fresh non-Perfeng target

Choose a new disposable target owned by a non-Perfeng environment. Reserve it,
save its create plan, and stop for approval of the exact path and digest.
After approval, apply and verify. Keep `verified.json`, `nodes.json`, and
`repeat.log` as proof of both Ready roles, the expected inventory, and a
zero-change repeat plan.

Authorize the probes for this target. Set `TARGET` to the registered key and
`CREATE_EVIDENCE` to the absolute path to the successful create attempt's
`verified.json`. Use the same registry, reviewed provider revision and locked
Python environment as the create operation.

```bash
bash "$REGISTERED_KIND" qualify-baseline "$TARGET" "$CREATE_EVIDENCE"
```

From the provider checkout, the equivalent command is

```sh
just kind qualify-baseline "$TARGET" "$CREATE_EVIDENCE"
```

The launcher holds the registered target lock, verifies the completed create
plan and current state and UID, and reads the probes from the reviewed
provider commit. It requires a disposable baseline and a vacant
`kind-rehearsal` namespace. The pinned DNS and PVC Jobs must both complete.
The PVC Job writes in one container and reads the same data in another
container using the `standard` storage class.

On success the command prints the private `baseline-qualification.json` path
under the create attempt's `probes.*` directory. Leave those fixtures for
approved teardown. If the command stops after starting a probe, inspect
`qualification.log` and the phase receipt in that directory. Use the recorded
fixture UIDs to diagnose the Jobs and PVC on the registered target. The runner
will refuse a retry against an occupied namespace. Leave cleanup to separately
approved Operations recovery or teardown.

Run bootstrap twice with the reviewed pin. Compare the two private receipts
and confirm that each has the same manifest digest, successful rollouts, an
empty diff, and the registered UID.

Save a separate encrypted destroy plan and stop for its exact approval.
After approval, run destroy and retain the verified absence and retirement
records. Submit a non-secret summary that identifies the exact provider
commit, qualification target, Ready roles, DNS and PVC outcomes, repeat-plan
result, both bootstrap results, and teardown outcome. Keep the approval,
state, kubeconfig, key, plans, and detailed execution logs in Operations
storage. Publish the reviewed provider revision only after qualification.

### DNS and storage runner decision

**Keep the single kubectl procedure above.** The
[#262](https://github.com/stanimirivanov/k8s-infrastructure/issues/262)
offline comparison found a smaller process count with Chainsaw, but it
would add a binary and another assertion format while leaving ownership,
creation and evidence handling in the provider. No runner installation,
resident controller or additional approval is required.

The experiment used the [same four resources](../clusters/local-kind/iac-pilot/rehearsal/probes.yaml)
at provider revision `210561fec5c6c71be3b56b5884e2984815852741`.
Both clients read synthetic responses for those exact objects, with UIDs
and statuses supplied by a loopback API double. Only the wait and final
Job and claim checks varied. The lock, create receipt, target UID checks,
vacant namespace check and immediate recording of all four create responses
stay outside either observer. A name lookup cannot recover the original UID
after replacement.

| Observation step | kubectl v1.35.0 | [Chainsaw v0.2.15](https://github.com/kyverno/chainsaw/releases/tag/v0.2.15) |
| --- | --- | --- |
| Linux amd64 executable | Existing 58,597,560 bytes | Additional 195,289,250 bytes |
| Successful child processes | One wait and three gets | One test with three assertions |
| Successful HTTP reads including discovery | 11 | 16 |
| Observation code | 32 Python lines using the shared Job assertion | 44 YAML lines plus UID injection and invocation |
| Median elapsed, five local successes | 381 ms (359–416) | 290 ms (277–302) |
| Reads required | Get Jobs and PVC, list/watch Jobs | Get namespace, Jobs and PVC, poll assertions |
| Evidence | Provider phase receipt with original UIDs | JSON operation report omitted the fixture UIDs |

The [storage functions](../scripts/providers/local_kind/registered_qualification.py)
contain 73 nonblank lines including the shared checkout cleanup branch.
Replacing 32 observation lines leaves 41 shared lines and at least 44
candidate lines. Both paths still need discovery, namespace reads and
creation of the namespace, claim and two Jobs. Neither observer needed a
write or delete in the replay. The candidate selected the existing
`kind-rehearsal` namespace with `--skip-delete`. Its three resource
assertions matched the recorded UIDs, required Complete without Failed
and valid condition statuses on each Job, and required a Bound standard PVC.

Each trial used an empty client cache and synthetic kubeconfig. Timing
includes client startup and JSON reporting for the candidate. A 500 ms
test wait or per-assertion timeout kept the replay bounded. Both clients
rejected a failed Job, contradictory conditions, malformed status, wrong
class, Pending claim, replaced Job and timeout. A Failed-only Job can
consume the native wait budget because it never becomes Complete. The
supported wait remains 150 seconds under the outer operation deadline.
The [registered tests](../tests/test_registered_qualification.py) also
exercise namespace, claim and target replacement, retained failure receipts
and refusal to adopt an occupied namespace.

**Live comparison pending.** These timings exclude scheduling, DNS, storage
provisioning and the common launcher. They establish no live parity.
Before reconsidering adoption, separately authorize a named disposable
baseline and adequate headroom or an idle window. Compare observers against
the same created UIDs under the target lock. Record elapsed time, API access,
both outcomes and private evidence. Stop on identity drift or failure and
retain the fixtures for separately approved recovery or teardown.

### Restore the neutral file to a fresh claim

**Offline fixture only. Live restore pending.** This optional drill follows
a successful disposable `kind-baseline` qualification. It never runs as
part of bootstrap or `qualify-baseline`. The source is the public BusyBox
file written by the [PVC Job](../clusters/local-kind/iac-pilot/rehearsal/probes.yaml).
Never substitute a consumer volume, database or executable.

Run `uv run --locked --offline --no-sync python -m pytest -q --disable-socket tests/test_neutral_restore.py`
for the [offline replay](../tests/test_neutral_restore.py). Temporary
directories stand in for mounts. It checks the manifests, streams synthetic
bytes, removes the simulated source, restores, compares and exercises
failure and retention. It cannot establish Kubernetes recovery.

#### Approve and identify one attempt

Obtain separate approval for the registered key, disposable declaration,
pin, daemon, exact kubeconfig and context, create receipt, namespace,
new resources, exec access and idle window. Use the four manifests from that pin individually. Never submit the directory as a batch.

Hold the existing registration lock exclusively through the drill.
Record the registration, provider revision, verified create digest, context,
`kube-system` UID, namespace UID, completed `pvc` Job UID, Bound `probe-data`
UID, PV name and UID in a new private attempt record. Compare live identities
with the registration, create evidence and storage phase receipt. Check the
PV claimRef UID. Require every new name below to be vacant. Stop on any
mismatch. Recheck the cluster, namespace and involved object UIDs before
each write and before accepting results.

For each Kubernetes operation below, prefix the arguments with
`timeout 40s kubectl --kubeconfig "$KUBECONFIG" --context "$CONTEXT" --request-timeout=30s -n kind-rehearsal`
using only the dedicated absolute path and exact registered context.
For waits use a 165-second outer timeout and 155-second request timeout.
Use `create -f FILE -o json` once per manifest. Record each returned UID
immediately. Never apply over existing objects or retry a partial write.

#### Export, import and compare

1. Set `umask 077` and enable Bash noclobber with `set -C`. Work in an empty
   mode-0700 directory on private laptop storage outside Git, target state,
   Docker and all volumes. Use absolute manifest paths. Check `df -B1` for
   this filesystem and Docker backing storage. Require `test "$FREE_BYTES" -ge 33554432`
   on each. If shared, require `test "$FREE_BYTES" -ge 67108864` instead. This is a drill floor for two 16 MiB
   claims and an at-most 8 MiB file plus evidence. Allow separate headroom
   for images, logs and other workloads. Requests do not reserve disk.
2. Create [`export.yaml`](../clusters/local-kind/iac-pilot/rehearsal/restore/export.yaml). Wait with `wait --for=condition=Ready pod/probe-export --timeout=120s`.
   Confirm the sole mount is the original claim, read-only. Require
   `exec pod/probe-export -- cmp /bin/busybox /data/probe` to succeed.
   Redirect only stdout of `exec pod/probe-export -- sha256sum probe` to
   `source.sha256`, then `exec pod/probe-export -- head -c 8388609 probe`
   to `probe`. Never allocate a TTY. Require exactly one checksum line
   containing 64 lowercase hex digits, two spaces and the literal `probe`.
   Check `test -s probe`, `test "$(stat -c %s probe)" -le 8388608` and
   `sha256sum --check --strict source.sha256`. The extra byte detects
   truncation at the limit. Keep both mode-0600 files private.
3. Create [`claim.yaml`](../clusters/local-kind/iac-pilot/rehearsal/restore/claim.yaml) then [`import.yaml`](../clusters/local-kind/iac-pilot/rehearsal/restore/import.yaml) so WaitForFirstConsumer can bind.
   Wait for `pod/probe-import` Ready as above. Require `restore-data` Bound
   on `standard`, a different claim UID **and** different PV name and UID,
   and its own matching PV claimRef. Reject a pre-existing destination file
   with `exec pod/probe-import -- test ! -e /data/probe`. Recheck the local
   size and checksum. Stream the private file with
   `exec -i pod/probe-import -- dd of=probe bs=65536 conv=fsync < probe`.
   Require exit zero. The two helpers sleep for 270 seconds with a 300-second
   deadline. Let the writer terminate successfully before verification.
4. Create [`verify.yaml`](../clusters/local-kind/iac-pilot/rehearsal/restore/verify.yaml). Run `wait --for=condition=Complete job/probe-verify --timeout=150s`.
   Require the same Job UID, Complete true, no Failed condition true and
   exit zero. The verifier mounts only the fresh claim read-only and uses
   `cmp` against its own digest-pinned image. It cannot read the export.
   All containers request 10m / 16Mi and are limited to 100m / 32Mi.
   The Job has a 120-second deadline and no retries. Record limits, free
   bytes, digest, elapsed time, UIDs and outcome separately from the baseline
   receipt. Keep the original PVC intact throughout.

#### Failure and disposal

Stop at the first nonzero exit. Preserve the status, failed stage and
private files, including partial output. Never promote baseline success
to restore success. For a failed identity check use `test` on the expected
and observed values and stop on exit 1.

| Local signal | Next inspection |
| --- | --- |
| Missing file or failed checksum | Inspect the attempt directory and source UID. Preserve corrupt bytes and the original checksum. Never regenerate it from the damaged file. |
| Free-space test returns 1 or a write fails | Recheck both filesystems and node DiskPressure. Do not prune volumes or lower the floor. |
| Wait fails or timeout returns 124 | Check the recorded Pod or Job UID and conditions, PVC phase and scheduling events. A timeout does not prove the remote process stopped. |
| Comparison fails or Job reports Failed | Check the verifier exit code, source digest and both PV bindings. Never reuse the failed claim for another attempt. |

Use the same bounded context for `events --for job/probe-verify --types=Warning`
and `logs job/probe-verify --tail=20 --limit-bytes=4096`. Keep diagnostics
private. Preserve all objects until separately approved registered teardown.
Verify absence against the recorded target and check that the external copy
still passes its checksum. Only after explicit retention release may the
owner remove those exact local files. A new run needs a fresh attempt.
[Loss scope and consumer responsibilities](database-and-storage.md#retention-and-recovery-semantics)
remain separate.

## Recover a stopped operation

Each JSON object in a declaration or private receipt must have unique
field names. Repeating a name even with the same value or a different
JSON escape spelling makes the input ambiguous. If an older input fails
this check, stop. Preserve the original bytes privately and inspect them
against the approved source and revision with the owner before any further
operation. Do not edit, normalize, regenerate or delete the evidence.

- For a busy lock, wait for the holder to exit. Inspect the running operation
  before retrying. The lock files persist between operations.
- For a dirty environment checkout or unavailable pin, restore the reviewed
  inputs, obtain the pinned commit locally, and retry with the same key.
- If initialization fails, review the private `init.log` and verify the
  OpenTofu version and checksummed provider archive in the selected mirror.
- If saved plan compatibility or backend evidence fails, restore OpenTofu
  1.13.10 and the reviewed kind provider 0.0.4 mirror and lock. Verify the registered
  paths and current state under the target lock. Follow the
  [compatibility checks](development/registered-kind-lifecycle.md#saved-plan-compatibility)
  before upgrading. Keep the original attempt private. Obtain fresh review
  for a replacement plan only after resolving any pending operation.
- For a Docker ID mismatch, redirected path, existing state or occupied
  cluster name, have Operations verify the registration and the existing
  infrastructure before retrying.
- If an interrupted planner leaves an empty state file or local backend lock
  metadata, diagnose it under the registered target lock. Have Operations
  verify that OpenTofu has exited, any state file is empty, and no apply ran
  or cluster exists for the target. Retain private evidence and use an
  explicitly approved Operations recovery to move only artifacts proven to
  be abandoned before retrying.
- A failed plan can leave private `init.log`, `plan.log`, and `show.log`
  under its attempt directory. A completed review has `REVIEW.md`,
  `plan.txt`, `saved.tfplan`, and `SHA256SUMS`. After correcting the
  failure, run a fresh plan and use its own review and digest.

- An apply attempt writes `active-apply.json` in the target's private plan
  directory and `apply-attempted.json` in the selected `plan.*` attempt before
  starting OpenTofu. If `applied.json` is absent, preserve those files along
  with `apply.log`, state, and Docker inventory for explicit Operations
  recovery. An error or interruption can leave partial infrastructure. Have
  Operations establish the native outcome under the target lock and review
  the next action. Retrying the same or another plan is blocked while the
  outstanding attempt is unconfirmed.
- If `applied.json` exists, `verify` can finish identity registration and retry
  readiness and the repeat plan using the same saved snapshot. Review
  `identity-observed.json`, `verify.log`, `nodes.json`, and `repeat.log` as
  available. If state, daemon, kubeconfig endpoint, CA, or UID changed, preserve
  the evidence and have Operations review the binding before proceeding.
- `verified.json` records the exact approved plan and live UID after the
  repeat plan succeeds and the final node inventory passes. The active apply
  record is cleared after verification.
- If bootstrap stops before success, inspect the private render, ownership,
  apply, rollout and diff logs present in the attempt. For a foreign namespace
  or changed UID, have Operations review ownership and identity before any
  further mutation. For rollout or diff failures, review the controller events
  and the pinned overlay before retrying. A retry creates a new attempt.
- If a destroy plan exceeds 2 MiB or fails private file checks, stop.
  Preserve the original, key and private attempt evidence for Operations.
  Check ownership, modes and size without printing the contents. Never
  edit or truncate an approved file. Resolve any pending attempt first.
  If a new plan is needed, resolve the size or custody problem before
  planning again and obtain fresh approval.
- Destroy journals its exact approval before applying and preserves the
  registration if OpenTofu fails or the empty-state and absence checks fail.
  If `destroy-applied.json` and the live registration exist, run `destroy` again
  with the same arguments to resume the checks and retirement. If a crash left
  `active-destroy.json` after the registration was archived, have Operations
  match the journal to `destroy-verified.json` and `retired-registration.json`
  and confirm the empty state and node absence under the registry and target
  locks. Clear only the stale journal through explicit Operations recovery.
  If only `destroy-attempted.json` exists, use explicit Operations recovery to
  establish the state and Docker outcome under the target lock. Retain the key,
  ciphertext, registration, journals and diagnostics privately for that review.

### Disposable checkout first-create audit

Set `metadataAudit: true` in the fresh `kind-perfeng-checkout` declaration
for a cluster whose name ends in `-disposable`. Registration and the saved
plan bind the policy digest. The single API server starts with blocking-strict
JSON audit logging for Secret and ConfigMap mutations at Metadata level.
The checkout bootstrap receipt identifies the reviewed policy. Deploy must
verify a fresh native audit event on that registered UID before granting the
first Secret write. A target originally created without the audit mount needs
a separately reviewed substrate change. Do not grant the writer on that target.
