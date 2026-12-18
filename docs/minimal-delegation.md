# Minimal-demo namespace and operation delegation

- Status: [Implemented](../README.md#status). Require live authorization and withdrawal evidence on the selected target.

## TL;DR

- The provider installs narrow Roles, identity bindings, quotas and admission
  rules for a named minimal-demo target.
- Use explicit `<consumer>-apps`, `<consumer>-data` and `<consumer>-demo-support`
  workload namespaces. The provider owns the separate launcher namespace.
- Approve one exact application or data Job attempt at a time. The attempt
  binds one launcher identity, one Job name and one reviewed Pod specification.
- Opt in an existing deployment observer to read the exact Job and watch its
  creation from an empty list. Withdraw both grants when the attempt ends.
- On a registered kind baseline, use its locked delegation command and offline
  render for the exact cluster name.
- Qualify the permissions and filesystem on a disposable target. Keep the
  receipt, Pods and retained claim for inspection.

## Ownership and scope

This gate implements [M10-PR18](https://github.com/stanimirivanov/k8s-infrastructure/issues/63).
Use the [runtime contract](https://github.com/stanimirivanov/fleetiq-deploy/issues/91#issuecomment-7070957050)
and [resource ledger](https://github.com/stanimirivanov/fleetiq-deploy/issues/92#issuecomment-7071204249)
for consumer-specific Jobs, places and production claims. This provider gate
installs infrastructure authority. The consumer owns application, data and
support desired state and remains responsible for workload credentials and
operation receipts.

Prepare the three workload namespaces with the exact consumer label
`k8s-infrastructure.io/consumer` and Pod Security Admission enforcement
`baseline` at `v1.35`. The provider binds `demo-reconciler` from the separate
`<consumer>-demo-operations` namespace into those exact workload namespaces.
The reconciler manages routine-owned ConfigMaps and private ClusterIP
Services in the three workload namespaces. It can create retained claims
named `demo-ordinary-*` and observe Pods and events. It manages routine-owned
Deployments and StatefulSets in apps and demo-support and can observe
CloudNativePG Clusters in data. Routine ConfigMaps, Services and workload
controllers must carry `k8s-infrastructure.io/demo-routine: "true"`. Keep the
label off operator-owned objects and their templates.

Routine controllers select Pods carrying that label and use the dedicated
`demo-routine-runtime` ServiceAccount with
`automountServiceAccountToken: false`. Each has one bounded container and up
to one replica on the owned worker. Changes to Deployments use `Recreate`.
StatefulSets mount separately requested claims instead of creating them from
claim templates. Allowed volumes are emptyDir, ConfigMap, downwardAPI and
routine claims. Admission refuses Secret env references, Secret/image-pull
credentials and projected tokens. The reconciler cannot update or delete an
operator-owned controller by adding the routine label. Local quotas bound
the controller and Pod inventory, CPU and memory in apps and demo-support.
The quotas account for operator Pods in those namespaces too. The reviewed
consumer workflow still serializes shared worker phases and accounts for
initializer and replacement overlap.

The consumer's separately authorized credential operator owns namespaced
Secret writes and credential-bearing controller writes in apps and
demo-support, along with CloudNativePG Cluster writes and database credential
references in data. Use the scoped deployment workflows for
[database and bootstrap](https://github.com/stanimirivanov/fleetiq-deploy/issues/96),
[administrative Jobs](https://github.com/stanimirivanov/fleetiq-deploy/issues/100)
and [retained simulator Jobs](https://github.com/stanimirivanov/fleetiq-deploy/issues/104).
The [issuer](https://github.com/stanimirivanov/fleetiq-deploy/issues/102),
[receiver](https://github.com/stanimirivanov/fleetiq-deploy/issues/107) and
[RustFS](https://github.com/stanimirivanov/fleetiq-deploy/issues/108) workflows
own their support-service credentials.
Those workflows supply the reviewed manifests and own their scoped operator
permissions. This provider profile grants the routine reconciler neither
Secret access nor CloudNativePG mutation. Keep credential material and
credential-bearing inputs in operator-owned Secrets and claims outside the
`demo-ordinary-` prefix. Use Secret references in visible specs. Keep
credential-bearing configuration outside routine-owned objects. Namespace
creation and cluster API or RBAC changes remain provider operations.

## Approve an operation

An operation document comes from a reviewed workflow. It names one concrete
Job attempt in the application or data namespace and includes one regular
container and, where needed, a bounded initializer. For example, a neutral
application attempt with the filesystem probe image uses this input:

```json
{
  "name": "neutral-attempt-01",
  "namespace": "example-apps",
  "deadlineSeconds": 60,
  "podSpec": {
    "securityContext": {"runAsUser": 65532, "runAsGroup": 65532},
    "containers": [{
      "name": "operation",
      "image": "docker.io/library/python:3.12.16-slim-bookworm@sha256:0f086103b026048cc50cb5da25ec435c023c5241a83fc44daea593377abc61c4",
      "command": ["python", "-I", "-B", "-c", "print('neutral operation')"],
      "resources": {
        "requests": {"cpu": "50m", "memory": "32Mi"},
        "limits": {"cpu": "200m", "memory": "64Mi"}
      }
    }]
  }
}
```

Review every image, command, credential reference, mount and resource bound.
Store the document outside Git and supply references instead of secret values.
To delegate observation, add `"observer": {"kind": "ServiceAccount", "name":
"job-observer", "namespace": "deployment"}` to the operation document. An
individual Kubernetes `User` uses `kind` and `name`, with the exact authenticated
username. Select an existing identity whose other roles and group memberships
provide no additional Job permissions. Include this subject in the existing
attempt review. The subject participates in the operation digest. A document
without `observer` keeps its existing digest and authorization.

Use the preview's digest to identify the approved attempt. Render its exact
Job manifest offline into a private file for the launcher:

```sh
(
  umask 077
  uv run --locked --offline python -m scripts.minimal_delegation job \
    --consumer example --docker-context default --state-root /private/state \
    --https-port 18443 --operation /private/attempt.json > /private/attempt-job.json
)
```

The provider creates a digest-named launcher and a separate runtime ServiceAccount.
The launcher can submit the exact new Job and read that Job and its reviewed
template. Native admission binds the launcher to the reviewed PodSpec. The
runtime account carries no API grants or mounted API token. The Job has one
completion, no controller retry budget, an explicit deadline and worker
placement. The application namespace keeps simulator Jobs with ingestion. The
data namespace can host a separately reviewed administrative operation.
The deployment operator reviews and stages any Secret and ConfigMap references
before approval. Stage immutable operator-owned inputs for attempts that
consume credentials or execute commands from configuration.

The observer grant provides Batch Job `get`, `list` and `watch` for the
reviewed Job name in its workload namespace. Collection list and watch
require `fieldSelector=metadata.name=<reviewed-job-name>`. Kubernetes also
serves a deprecated watch route scoped by the Job name in its path. Use the
collection route with the exact selector for this workflow. Before the initial
POST, list that name as the observer, verify `items` is empty and retain the
list's `metadata.resourceVersion`. Start a namespaced Job watch with the
same selector and that resource version. Use the first `ADDED` event to obtain the
server-assigned UID and compare the named GET with it. Treat an expired watch
version, a missing creation event, or different Job identity as incomplete
observation. The [Kubernetes RBAC resource-name rules](https://kubernetes.io/docs/reference/access-authn-authz/rbac/#referring-to-resources),
the [Batch Job API](https://kubernetes.io/docs/reference/generated/kubernetes-api/v1.35/#job-v1-batch)
and [watch version semantics](https://kubernetes.io/docs/reference/using-api/api-concepts/#semantics-for-watch)
define this behavior.

## Configure and inspect

Use the same exact context, private state root and HTTPS port selected at cold
bootstrap. Complete the owned [network](minimal-network.md) and [database](minimal-database.md)
provider setup before installing delegation. The workload namespace owner
creates the named namespaces first. Preview is offline:

```sh
uv run --locked --offline python -m scripts.minimal_delegation configure \
  --consumer example --docker-context default --state-root /private/state \
  --https-port 18443 --operation /private/attempt.json
```

After separate approval for the exact target, repeat with
`--confirm-target example-local --execute`. Omit `--operation` to select the
base namespace delegation. The provider installs quota and admission controls
and exercises their admission behavior before enabling the corresponding
RoleBindings. The named provider lock serializes configure calls. Configure
checks all three workload namespaces for another attempt grant or an active
or incomplete owned Job. Repeating an attempt with an existing Job checks
its identity and reviewed envelope. For a watched attempt, configure
requires the existing observer binding before publishing the handoff. A
recorded withdrawal blocks further configure calls for that same attempt.
The provider records completed phases and the last observed grant in a
private `<target>.delegation-configure-*.json` receipt. If configure is interrupted,
inspect the exact grants and the receipt before retrying. Run `health` with
the same inputs and explicit target confirmation for live inventory.
The preview and configure receipt identify the observer subject and the
attempt RoleBinding. Use that identity, target, namespace, Job name and digest
for handoff. Review which groups and roles affect the observer on the target.
A `Forbidden` on collection reads warrants checking the selected namespace,
exact `metadata.name` selector and binding. Treat a withdrawn attempt as
retired and prepare a fresh reviewed name for the next attempt.

### Registered kind targets

For a verified [registered kind baseline](registered-kind-targets.md), use the
registration's exact cluster name for preview and Job rendering. The render
binds the attempt digest to that cluster name and selects its dedicated kind
worker by hostname. Review it before installing the grant.

```sh
uv run --locked --offline python -m scripts.minimal_delegation configure \
  --registered-cluster "$CLUSTER" --consumer "$CONSUMER" --operation "$OPERATION"
uv run --locked --offline python -m scripts.minimal_delegation job \
  --registered-cluster "$CLUSTER" --consumer "$CONSUMER" --operation "$OPERATION"
```

For a registered Job, include this object in the same reviewed operation
document. Use the identity from the existing registered target handoff.

```json
{
  "target": {
    "registration": "example/demo",
    "clusterName": "example-demo",
    "kubeSystemUid": "8e0bc4e9-7822-45c1-906f-608952bfb612"
  }
}
```

The offline preview includes these fields in the attempt digest. The registered
launcher verifies them against the selected registration and its live UID
before applying any grant. A replacement cluster requires a reviewed operation
for its new identity. The existing isolated profile keeps its input format.

Bootstrap the provider's locked Python environment with `make bootstrap`.
For regular delegation, prepare the same three consumer-owned namespaces and
provider `local-retained` StorageClass described above. The operation input is
a mode-0600 file outside the two checkouts. Run the provider command on the
clean checkout at the environment's reviewed provider pin:

```sh
just kind delegation "$TARGET" "$ENVIRONMENT" configure "$CONSUMER" "$OPERATION"
just kind delegation "$TARGET" "$ENVIRONMENT" health "$CONSUMER" "$OPERATION"
just kind delegation "$TARGET" "$ENVIRONMENT" withdraw "$CONSUMER" "$OPERATION"
```

These commands select the explicit registered target and use its dedicated
kubeconfig, context and kube-system UID under the registry's target lock.
The same commands are available as `bash "$REGISTERED_KIND" delegation …`.
Before enabling grants, configure proves admission with server-side dry runs.
It waits within the control deadline if the admission policy has yet to see
the reviewed PodTemplate. If that wait expires, inspect the binding's parameter
and the private configure receipt before retrying the same reviewed operation.
Omit the operation for base configure or health. After an interruption, inspect
the private configure or withdrawal receipt in the registration's
`.plans/<owner>/<target>/delegation.<kube-system-uid>/` directory. Withdraw with
the original reviewed operation and keep the retained attempt controls until
the existing retirement procedure applies.

### Watch-gated launch

For an identity-bound registered attempt, add an approved `observer` and
`"launchWindowSeconds": 120` to the reviewed operation. Use a whole number
from 1 through 900. The duration changes the operation digest and the launcher
identity. The original observer RoleBinding's Kubernetes creation time starts
the window, including time spent preparing the observer and handing off to the
second operator.

The approved preparation process starts the observer with its own credentials
and runs the existing registered configure with one end of an anonymous Unix
stream socket pair inherited on descriptor 7. The observer holds the other end
outside the provider's target lock and keeps it connected until handoff. The
provider sends a single JSON line with the fresh `nonce`, cluster
`incarnation`, Job `namespace` and `name`, `operationDigest` and approved
`observer` subject. The launcher and observer use separately authenticated
credentials in their original custody. The preparation socket carries only
readiness data.

After receiving the challenge, the observer lists Jobs with field selector
`metadata.name=<reviewed-job>` in the exact namespace, verifies that `items`
is empty and saves the list's `metadata.resourceVersion`. It starts the
bounded streaming list with the same selector, that version as
`resourceVersion`, and `watch=true`, `sendInitialEvents=true`,
`resourceVersionMatch=NotOlderThan` and `allowWatchBookmarks=true`. After an
empty initial snapshot and a `BOOKMARK` event carrying
`k8s.io/initial-events-end: "true"`, it returns a single JSON line with the
challenge fields plus `emptyListResourceVersion` and `initialBookmark`. The
latter is the watch event, including its distinct resource version in
`object.metadata`. Abort preparation if the initial snapshot contains a Job
or the stream errors, disconnects, or fails to initialize in time. Keep
watching the exact Job through submission. [Kubernetes watch semantics](https://kubernetes.io/docs/reference/using-api/api-concepts/#streaming-lists)

Configure stages a closed launcher admission policy and checks that the
launcher has no effective Job CREATE grant. It records the observer binding
UID and fixed UTC cutoff in the private
`<target>.delegation-configure-<launcher>.json` receipt. Once the live
acknowledgment is verified, configure checks the native cutoff policy and
records activation intent before creating the launcher RoleBinding. It
rechecks the target and both bindings, confirms effective launcher CREATE
authorization, and releases the target lock before publishing the handoff. The second operator uses the existing handoff with
`launchGate.handoffReady` set to true for one native CREATE. Kubernetes stamps
CREATE before validating admission, which closes launch at the cutoff even
while the launcher credential and its binding remain valid. [Kubernetes v1.35 CREATE storage path](https://github.com/kubernetes/kubernetes/blob/v1.35.0/staging/src/k8s.io/apiserver/pkg/registry/generic/registry/store.go)

If preparation ends before consuming valid readiness, a fresh preparation
channel can retry while the original observer binding, staged controls and
cutoff remain valid. An earlier acknowledgment belongs to its original
channel and challenge. If activation intent exists, repeat configure for
read-only reconciliation of that same attempt. An observed launcher binding
must match the recorded intent. Reconciliation records its UID and any exact
Job found, preserves the cutoff, and reports `handoffReady` as false. Missing
or conflicting evidence requires operator inspection of the original receipt.

If the observer disconnects after handoff, stop launcher use and replay the
exact-name watch from the original `emptyListResourceVersion`. Retain the
initialization bookmark for evidence. A Job stamped before the cutoff can
appear later. If activation intent exists and no Job is visible, withdrawal
revokes launcher CREATE and retains exact-name observation while the outcome
is unresolved. Close the watch and repeat the same withdrawal once the Job
and its owned Pods are terminal. An attempt that never recorded activation
intent can be withdrawn as unused.

### Close an expired registered attempt

On a disposable `kind-recovery-qualification` target with
[`audit.delegationClosure` enabled](registered-kind-targets.md#delegation-closure-audit),
configure verifies the reviewed native audit policy and records the
starting point before establishing the fixed cutoff in the approved data
namespace. Admission reserves the exact namespace and Job name for the
reviewed launcher even when the submitted Job lacks the marker.
Configure records that admission could open before it replaces the closed
policy. An interruption after that checkpoint requires the original
policy identity, fixed cutoff and complete native audit proof.

The provider reads the intact active file in byte ranges of at most 1 MiB,
up to the configured native file maximum of 16 MiB. Earlier records still
count toward the API server's event total and the original prefix digest.
The provider samples the native counter on both sides of the byte boundary.
Traffic may append to the same file while the provider reads that prefix. The
prefix must contain the complete counted records and pass the same identity checks.
Only the credential-free projection is retained outside the node, with its
existing 1 MiB limit. If preparation reports an unavailable or discontinuous
native log, preserve the file and attempt journal for Operations review.

After cutoff, repeat the registered withdrawal using the original operation.

```sh
just kind delegation "$TARGET" "$ENVIRONMENT" withdraw "$CONSUMER" "$OPERATION"
```

The provider verifies revocation and accounts for native Job POSTs and
server-side apply PATCH requests through the cutoff and revocation. A
pending request, ambiguous response, missing stages, rotated log or
API-server restart leaves the attempt unresolved and preserves the
observer. An accepted CREATE supplies the server-assigned UID. A recorded
UID remains available for reconciliation when audit is inconclusive or
the Job is missing or conflicts. Operations must reconcile that UID
before starting another attempt.

The provider writes the closure disposition before removing the exact
observer binding. Retry an interruption with the same operation and
cutoff. Retry verifies the saved proof manifest and its capture before
releasing the observer. A completed closure permits configuring a fresh
reviewed name and operation digest. The prior reservation and admission controls
stay in place until provider retirement.

The closure adds `version: 2` and
`reason: closed-without-accepted-job` to the withdrawal receipt. The
existing `target`, `incarnation` and `operationDigest` bind the
registration, cluster incarnation and reviewed attempt. The
`auditInterval` contains `startUtc`, `endUtc`, `cutoff` and
`proofDigest`. The latter is a `sha256:` digest of the private proof
manifest serialized as sorted-key UTF-8 JSON with standard Python
spacing. The proof manifest binds the target, attempt, audit source,
boundary audit IDs, native interval digest and projected capture digest.
Operations keeps the manifest and credential-free capture in the private
delegation evidence directory. The original audit log stays inside the
registered node. Share only the receipt. Other withdrawal outcomes retain
the original receipt format.

### Registered read-only refresh

Run one refresh from the reviewed provider checkout as the approved Linux
operator. Use the registration key and the 64 lowercase hexadecimal digits
from the reviewed operation digest.

```sh
just kind delegation "$TARGET" refresh "$ATTEMPT_SHA256"
```

The launcher needs Just, Bash, GNU coreutils and Linux Python 3.12 or later.
Refresh uses a dedicated Unix stream socket and works without Docker, sudo,
the private registry, a provider kubeconfig or a Python dependency environment.
The request has no activation, issuance, client control or Kubernetes mutation
verb. Access to those functions remains with the separately authorized
Operations identities. An operator can run refresh again after the original
invocation exits. The original Job launch cutoff still applies.

#### Publish the handoff

Operations publishes root-owned JSON outside the checkout and registry at the
fixed path `/run/registered-kind/delegation-refresh/<owner>/<target>/`.
Keep the authority directories root-owned and free of group or other write
access. Give the approved operator directory traversal and group or ACL read
access to the two regular files. Use file mode `0640` or stricter and publish
atomic replacements. Symlinks and multiply linked files are refused.

- `current.json` contains `version` (integer `1`), `target` (the registration
  key) and `kubeSystemUid` (the current verified `kube-system` namespace UID).
- `<attempt-sha256>.json` contains those fields and `attemptDigest` (the
  64-digit operation digest), `operatorUid` (the authorized Linux UID),
  `serviceUid` (the distinct status endpoint UID), and the approved absolute
  `socket` and `receipt` paths.

Hold the existing registered target lock across live UID verification with
the registered provider identity and atomic publication. Invalidate
`current.json` under that lock before a registered retirement or replacement.
Keep it invalid until the replacement UID is verified and published under the
lock. Refresh refuses a historical attempt if the current record is missing
or its UID differs from the attempt's UID, even with a matching retained
receipt. The launcher rechecks the handoff before returning verdicts.

When the endpoint is down, the protected current record supplies target
identity. If a replacement bypasses the registered lifecycle while the
endpoint is unavailable, refresh sees the last published UID until Operations
invalidates or updates that record. Invalidate it under the target lock
before relying on further refresh results.

Give the approved operator connect permission on the dedicated socket, for
example with mode `0660` and a restricted group. The approved service UID
owns the running socket peer. The socket and receipt may be held in directories
owned by root or the approved service UID with no group or other write
access. Use real paths. Keep the receipt credential-free and readable by the
approved operator without allowing operator writes, for example mode `0640`
with the approved service UID as owner. The publisher preserves the previous
complete receipt if an atomic replacement fails. Keep the provider checkout
under Operations control when using its output as qualification evidence.

#### Request and evidence

The socket carries one line-delimited UTF-8 JSON request and reply, up to 8192
bytes per record. The request contains `version`, `target`, `kubeSystemUid`,
`attemptDigest` and `budgetMs`. The latter is the remaining request time in
milliseconds. The launcher checks the local real and effective caller UID and
checks the connected peer UID using Linux `SO_PEERCRED`. The endpoint must
independently check the caller's kernel UID, current live cluster UID and
reviewed attempt before returning verdicts. It must report the identity it
verified. If the binding cannot be verified or differs from the request,
return a complete refusal record such as
`{"version":1,"refusal":"binding-mismatch"}`. The launcher refuses all
verdicts on this response. It treats an interrupted stream before a complete
response as an unavailable endpoint.

The reply contains the same four binding fields, `execution`, `projection`
and `custody` (`recorded` or `write-failed`). Each verdict contains `verdict`,
`reason` and `observedAt` (UTC date and time ending in `Z`, or null for an
unresolved observation). Use only the following reason codes.

| Verdict field | Verdict | Reason codes |
|:--|:--|:--|
| Execution | `in-progress` | `job-running` |
| Execution | `exited-zero` or `exited-nonzero` | `job-terminal` |
| Execution | `unresolved` | `job-unverified`, `job-timeout`, `job-unavailable` |
| Projection | `verified` | `projection-verified` |
| Projection | `unresolved` | `credential-unavailable`, `job-unverified`, `projection-pending`, `projection-reply-mismatch`, `projection-timeout`, `projection-unavailable`, `projection-unverified` |

Report a verified running Job as `in-progress` with its observation time.
Use `projection-pending` while the final read is pending. The
`projection-timeout` reason describes a timed-out final read after the Job
has reached a terminal state.

The trusted receipt uses the same binding and verdicts with `withdrawnAt`
(UTC or null) in place of `custody`. Publish a withdrawal time only when
Operations has verified the end of live observation.

Before enabling the new codes on the status service, pin the upgraded
launcher to the merged provider revision recorded by neutral qualification.
Keep using a launcher that accepts those codes while any receipts containing
them remain in use, including during a status-service rollback. Older
launchers refuse complete replies with unknown codes and disregard receipts
containing them.

The command returns JSON with two independently evaluated verdicts and an
`observation` field. The whole invocation has a 15-second watchdog. The
socket can use up to 14 seconds so the launcher can check evidence and return
a result.

- `live` reports both endpoint verdicts and its separate custody result.
  Investigate `write-failed` under Operations authority before relying on
  a later retained result.
- `unavailable` reports projection as unresolved with reason
  `endpoint-unavailable`. A matching receipt preserves the last verified
  execution verdict and its observation time.
  Missing, untrusted or mismatched receipt evidence leaves execution unresolved.
- `withdrawn` reports the verified withdrawal time and ends live observation.
  The historical execution verdict and its observation time remain available.

A missing or invalid handoff, unexpected caller, redirected endpoint or
mismatched reply fails without verdicts. Check the target key, current UID,
reviewed digest, directory ownership and read/connect permissions with
Operations. A complete invalid reply fails closed. An unavailable endpoint
can use the retained execution verdict. Run the existing registered management
or native Job observation separately for those lifecycles.

#### Neutral qualification

Run `make test` for portable protocol and verdict checks. Run
`make kind-plan-check` with the pinned Just binary for management and launcher
verification. The distinct-UID refresh tests also require a Linux
test environment where the fixture can assign temporary process and file
identities. In an isolated environment with a disposable `/run`, select
`KIND_REFRESH_PROOF=isolated-run` and filter the existing unittest file with
`-k DelegationRefreshTests` to test the fixed production lookup. This is a
qualification fixture for Operations and does not create Linux accounts,
start a cluster, or carry a product credential. Retain the restricted UID,
verdict/refusal outcomes, elapsed time, fixture isolation, and merged provider
commit with the evidence used by the downstream custody proof.

### Registered qualification

For the provider's neutral fixture, select a separately authorized fresh
disposable registration and a `qual-` consumer. The offline `qualify` preview
prints the single digest-qualified image. Stage that exact image on the
registered worker before running the gate.

```sh
uv run --locked --offline python -m scripts.minimal_delegation qualify \
  --registered-cluster "$CLUSTER" --consumer "$CONSUMER"
just kind delegation "$TARGET" "$ENVIRONMENT" qualify "$CONSUMER"
```

The fixture creates the neutral namespaces and observer ServiceAccount. It
validates and reuses the retained StorageClass if bootstrap installed it, or
creates one on a fresh baseline. It then runs the native delegation and quota
checks. The audited run has five serial cases with three 120-second and two
45-second launch windows. Allow up to 15 minutes for the qualification itself,
including those windows and the setup and withdrawal checks. The outer
940-second watchdog leaves time to publish a failure receipt. If the run times
out, preserve that receipt and use the registered withdrawal procedure for any
expired attempt before retiring the target.

The gated attempts use separate short-lived TokenRequest credentials for the
observer and launcher identities. The receipt covers pre-readiness denial,
in-window launch, observation and replay, cutoff denial while the grant and
credential are still valid, delayed readiness, interrupted activation, and
exact withdrawal.
Withdrawal checks fresh authorization as both original identities. The
interrupted case confirms that reentry preserves the cutoff and that
withdrawal revokes CREATE while retaining observation of the unresolved
attempt. The gate leaves its fixtures and receipt for inspection. Use the separately
approved registered destruction procedure to retire the disposable target.
Use the capped qualification below for the predecessor network,
CloudNativePG and retained-filesystem evidence.

## Disposable qualification and evidence

Use a fresh `qual-` consumer and the same reviewed source for the capped
bootstrap, network and database receipts. Use the `workerProbeImages` field
from the `qualify` preview with the
[reviewed delegation staging procedure](minimal-preparation.md#stage-reviewed-images)
to stage the two probe images on the original worker.

After authorization for this disposable target, run the native gate in the
admitted tooling cgroup:

```sh
uv run --locked --offline python -m scripts.minimal_delegation qualify \
  --consumer qual-demo-01 --docker-context default --state-root /private/state \
  --https-port 18443 --request /private/bootstrap-request.json \
  --host-id sha256:CURRENT_BOOT_DIGEST --confirm-target qual-demo-01-local --execute
```

The gate checks positive and forbidden API operations as the exact scoped
identities. It tests ordinary controllers, refused controller credential
paths, denied reconciler access to Secrets and operator-side CNPG admission.
It also dry-runs unrelated Jobs in the reviewed and a foreign namespace.
Its neutral observer lists the unused name, watches from the pre-submit
resource version and reads the first server-assigned UID. The launcher
submits one neutral Job. The gate checks terminal success and the exact Pod
owner, verifies that unfiltered, wrong-name and wrong-namespace reads and
Job mutations are denied, and checks that fresh launcher CREATE and exact
observer reads are denied after withdrawal. Negative observer reads pair the
raw requests with matching SubjectAccessReview decisions. Each workload
namespace opts into `local-retained` Filesystem RWO claims of whole 1–4Gi,
with at most four and 8Gi requested per namespace. The quotas measure requested storage. The installed filesystem
probe binds one neutral 1Gi application claim, verifies its Retain PV identity
and worker affinity, and checks a local ext4 mount. Two bounded Pods exercise
SQLite and POSIX lock exclusion with UID/GID 65532 and private 0700 directories
and 0600 files. Once the original writer exits, a replacement reads both
SQLite state and the checkpoint persisted by file fsync, rename and directory
fsync. The local-path helper gets its own bounded CPU and memory allocation.
The test also checks that an unrelated object survives unchanged.

The shared qualification deadline is 900 seconds. Individual filesystem Pod
waits are at most 90 seconds within that deadline. The private
`<target>.delegation-qualification.json` records source, target, admission,
binding, checks and outcomes. A failed gate leaves its neutral objects and
the last completed phase for diagnosis. Keep kubeconfig, raw diagnostics and
credentials outside Git. Record the reviewed, published provider commit in
the downstream qualification and compare it with the provider receipt's
`sourceProvenance`. Whole-target cleanup uses the separately confirmed
[cold-bootstrap removal procedure](minimal-bootstrap.md#failure-diagnosis-and-explicit-cleanup).

## Withdrawal and retained state

The consumer's controlled deployment operator inspects the exact Job status
and owned Pods under its separately scoped read access. It captures operation
identity, selected input and artifact fingerprints, exit status and
application results in its private receipt. Give downstream consumers the
sanitized receipt. The launcher has named Job and PodTemplate reads and does
not have Pod logs, exec or cleanup access.

Stop launcher submissions and close any observer watch connections. An
already-open server watch can continue after RoleBinding revocation. Verify
the exact attempt is unused or wait for its Job to reach a terminal condition
with all Pods accounted for and its receipt collected. If a launch was
interrupted or its CREATE result is ambiguous, inspect the exact attempt
under provider authority and resolve the original submission before declaring
the name unused, retiring controls or approving another attempt. An absent
Job at one instant or a client timeout leaves the submission unresolved.
Preview withdrawal with the same reviewed operation, then execute it on the
same exact target.

```sh
uv run --locked --offline python -m scripts.minimal_delegation withdraw \
  --consumer example --docker-context default --state-root /private/state \
  --https-port 18443 --operation /private/attempt.json \
  --confirm-target example-local --execute
```

Withdrawal verifies the target and the RoleBindings' subjects, role
references and ownership labels. It withdraws the launcher binding, confirms
denial of fresh CREATE requests, rechecks Job and Pod status, and withdraws
the observer binding when present. The private
`<target>.delegation-withdraw-*.json` receipt records the exact binding UIDs,
the last completed phase and the observed Job and Pod identities. If
interrupted, inspect the Job and receipt and repeat withdrawal with the same
operation. A retry refuses replacement bindings. If a Job appears after an
unused snapshot, withdrawal records the late Job's exact UID and retains its
observer binding while the Job or its Pods are active. Retry the same withdrawal
once the Job is terminal. The provider verifies the recorded UID and owned Pods,
then revokes observation and retains the Job and evidence. A replacement Job
still requires reconciliation. Keep the original receipt.

An already-authorized CREATE can still complete after the launcher binding
is withdrawn. The attempt admission policies, PodTemplate and tokenless
runtime stay in place. Under the separate provider retirement procedure,
remove the named parameterized ValidatingAdmissionPolicyBinding before
deleting its PodTemplate. Remove the remaining attempt controls only once
all outstanding execution is accounted for. Keep shared admission, namespace
state and the existing observer identity.

The deployment operator can then delete the exact owned Job and its Pods with
UID-scoped cleanup. Retain historical receipts and use a fresh reviewed Job
name and digest for another attempt after teardown. Preserve retained
PVCs/PVs and any Jobs whose evidence is pending. A replacement Pod test
establishes local persistence on the same worker. Loss of that worker or the
kind cluster remains a separate recovery condition.
