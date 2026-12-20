# Prepare a disposable minimal-demo attempt

- Status: [Implemented](../README.md#status). Staging alone cannot qualify an installed target.

## TL;DR

- Use the exact reviewed direct `minimal-demo` provider checkout, pinned tools,
  and an existing native Linux host and tooling scope.
- Preview a single reviewed selection offline. Explicit preparation observes the
  host and Docker and writes a new private attempt.
- Review the attempt and approve the pinned bootstrap invocation separately.
  Keep the selection, generated admission request and receipt together.
- Stage each reviewed qualification phase separately on the original owned
  nodes. Failed, interrupted and repeated operations preserve prior evidence.

## Prerequisites and reviewed values

The [cold bootstrap guide](minimal-bootstrap.md#scope-and-prerequisites) lists
the native Docker, physical store, cached node image and shared network
requirements. Provision missing prerequisites under their own authorization.
Use Linux amd64, Python 3.12 and the locked environment from `make bootstrap`.
Use kind v0.31.0 and kubectl v1.35.0. Stage verified binaries into a private
directory during tool setup and put that directory first on the scope's
`PATH`. The maintained setup commands verify the release checksums:

```sh
python3 -m harness hosted-stage kind "$tools"
python3 -m harness hosted-stage kubectl "$tools"
```

Preparation checks and records the kind, kubectl and Docker versions it sees.
Run it from the checkout containing the preparation command. Also prepare a
separate clean provider checkout at the exact reviewed bootstrap revision.
For the [FleetIQ book](fleetiq-demo-target-contract.md), use
`db9f01b7db30a4a72581781af35c04f38f9a1ec7` for that checkout. Obtain its full
Git revision and artifact digest from that checkout:

```sh
git rev-parse HEAD
git --no-optional-locks status --porcelain --untracked-files=all
uv run --locked --offline --no-sync python -B -m scripts.minimal_bootstrap source-digest
```

Keep the tooling scope open through preparation and any separately approved
bootstrap. Use an existing authorized scope, or explicitly start one as
described under [host admission](host-admission.md#commands-and-prerequisites).
The scope must actually enforce the reviewed budgets and contain the commands.
Collect the boot and current scope values from inside that scope in the
preparation checkout:

```sh
uv run --locked --offline --no-sync python -B -m scripts.host_admission_cli host-id --execute
uv run --locked --offline --no-sync python -B -c '
import json
from scripts.host_admission import digest
from scripts.host_observation import collector_cgroup
path = collector_cgroup().resolve(strict=True)
info = path.stat()
print(json.dumps({"cgroup": str(path), "cgroupId": digest([info.st_dev, info.st_ino])}))
'
```

Read and review the local endpoint before querying that daemon's Engine ID.
Use only a named context with the intended native Unix socket:

```sh
docker --context "$docker_context" context inspect "$docker_context" --format '{{json .Endpoints.docker.Host}}'
docker --context "$docker_context" info --format '{{json .ID}}'
```

Use one private ordinary JSON file with mode `0600` outside the provider
checkouts. Supply exact reviewed values in the following shape. Replace every
example path and identity. The attempts root must already exist, belong to the
operator and have no group or other access. Use a disposable `qual-` consumer
and its reviewed loopback HTTPS port.

After the physical disk reservations exist, read the identities of the exact
reviewed directories in the preparation checkout. Use the same account IDs and
paths in this command and the selection:

```sh
uv run --locked --offline --no-sync python -B -c '
import json
import sys
from scripts.host_admission import digest
from scripts.host_observation import host_id, ordinary_path

boot = host_id()
accounts = {}
for account, path in zip(sys.argv[1::2], sys.argv[2::2], strict=True):
    info = ordinary_path(path).stat()
    accounts[account] = digest([boot, info.st_dev, info.st_ino])
print(json.dumps(accounts, indent=2))
' data /srv/demo/data layers /srv/demo/layers runtime /srv/demo/runtime artifacts /srv/demo/artifacts
```

```json
{
  "version": 1,
  "providerRevision": "REPLACE_WITH_EXACT_40_CHARACTER_GIT_REVISION",
  "artifactDigest": "sha256:REPLACE_WITH_PINNED_CHECKOUT_DIGEST",
  "consumer": "qual-demo-01",
  "dockerContext": "default",
  "dockerEndpoint": "unix:///var/run/docker.sock",
  "dockerEngineId": "REPLACE_WITH_REVIEWED_ENGINE_ID",
  "loopbackHttpsPort": 18443,
  "hostId": "sha256:REPLACE_WITH_CURRENT_BOOT_DIGEST",
  "toolingCgroupIds": {"tools": "sha256:REPLACE_WITH_REVIEWED_SCOPE_ID"},
  "diskPhysicalIds": {
    "data": "sha256:REPLACE_WITH_REVIEWED_DATA_ID",
    "layers": "sha256:REPLACE_WITH_REVIEWED_LAYERS_ID",
    "runtime": "sha256:REPLACE_WITH_REVIEWED_RUNTIME_ID",
    "artifacts": "sha256:REPLACE_WITH_REVIEWED_ARTIFACTS_ID"
  },
  "attemptsRoot": "/private/demo-attempts",
  "memory": [
    {"id": "nodes", "kind": "workload", "limitBytes": 12884901888},
    {"id": "browser", "kind": "browser", "limitBytes": 1073741824},
    {"id": "tools", "kind": "tooling", "limitBytes": 2147483648,
     "cpuMillicores": 1000, "cgroup": "/sys/fs/cgroup/REPLACE_WITH_ACTUAL_SCOPE"}
  ],
  "disk": [
    {"id": "data", "category": "retained", "limitBytes": 11811160064, "path": "/srv/demo/data"},
    {"id": "layers", "category": "images", "limitBytes": 12884901888, "path": "/srv/demo/layers"},
    {"id": "runtime", "category": "runtime", "limitBytes": 4294967296, "path": "/srv/demo/runtime"},
    {"id": "artifacts", "category": "preparation", "limitBytes": 8589934592, "path": "/srv/demo/artifacts"}
  ]
}
```

The example budgets illustrate the full cold-bootstrap reservations. Review the
actual browser and tooling accounts and supply a cgroup identity for each
tooling account. For split Docker and containerd stores, use positive,
disjoint ext4 reservations across the required physical stores as described
in [admission inputs](minimal-bootstrap.md#admission-inputs). Keep this file,
all attempt files and the dedicated kubeconfig private.

## Preview and prepare

Use the repository's preparation command with the selected file and an explicit
path to the reviewed provider checkout. Preview reads the local Git checkout,
checks its revision and clean status, and validates the selection. Preview
prints JSON with `artifactVerified: false` and `liveAdmission: false`. It
creates no attempt or provider files and runs no Python from the selected
checkout.

```sh
uv run --locked --offline --no-sync python -B -m scripts.minimal_bootstrap prepare \
  --selection "$selection" --provider-checkout "$provider"
```

When approved to perform the read-only preparation, repeat with `--execute`
inside the declared scope:

```sh
uv run --locked --offline --no-sync python -B -m scripts.minimal_bootstrap prepare \
  --selection "$selection" --provider-checkout "$provider" --execute
```

Explicit preparation runs the pin's offline `source-digest` from a private
temporary archive of its committed files before checking the host. A match is
recorded as `artifactVerified: true`. Preparation then checks the boot and
tooling lifetime, listener, daemon, tools, shared network, cached image, name
availability, reviewed physical disk identities and resource floors. It
performs no cluster, network, Docker configuration, cache or host setup. Each
explicit check that reaches host observation uses a new private
directory as its `stateRoot`. It keeps `selection.json`,
`admission-request.json` and the completed `admission.json` there. The receipt
binds the provider revision and digests, exact target and port, daemon, hashed
disk and tooling identities, and the admission result. The request uses the
existing bootstrap schema and the digest from the reviewed checkout. A
refusal exits nonzero and keeps the inputs and safe diagnostic evidence. An
interrupted attempt may contain only the inputs. Retry by preparing a new
attempt, preserving every prior attempt directory.

## Review and separately authorize bootstrap

Require `artifactVerified: true`, `liveAdmission: true`,
`admission.admitted: true` and an exact match with the reviewed selection and
private request. Keep the tooling scope running. Immediately before handoff,
repeat the `prepare --execute` command above with the same selection and
provider checkout. Require a fresh admitted receipt and compare these fields
with the reviewed receipt:

- `selectionDigest`, `requestDigest`, `providerRevision` and `artifactDigest`
- `hostId`, `toolingCgroupIds`, `dockerEndpoint` and `dockerEngineId`
- `diskPhysicalIds` and `dockerStoreIds`

If any comparison differs, keep both attempts for review. Review the latest
receipt's paths before approving it, since rechecking allocates a fresh attempt
directory. Verify that `git status --porcelain --ignored --untracked-files=all -- scripts`
in `providerCheckout` prints nothing so the separately invoked pinned Python
command uses a clean source tree.

Run the latest receipt's `bootstrapCommand` to preview the exact target. It
quotes the working directory and arguments for a POSIX shell. For callers that
invoke a process directly, use `providerCheckout` and the separate argument
array in `bootstrapArgv` after `uv run --locked --offline --no-sync python -B`.
Authorized creation adds `--execute` to the same command. The historical pin
performs its own live resource admission before reserving ownership. The
operator's recheck binds the observed daemon and physical directory identities
at handoff. The historical `qualify` command does not accept a preparation
receipt and does not enforce those reviewed identities itself.

## Stage reviewed images

Run `stage-images` from the checkout containing the staging command after a
successful cold bootstrap. Keep the bootstrap and capability gates in the
reviewed provider checkout identified in the preparation receipt. This lets
staging use the prepared attempt at the historical FleetIQ book pin. Use the
same private attempt, bounded tooling cgroup and approved Docker daemon and
physical stores throughout.

For each phase, capture the inventory produced by the **reviewed provider
checkout**. Keep the producer output and the extracted inventory in the
private attempt. The asset checks download and verify public release
manifests and charts. Run those checks in the approved preparation window.

| Phase | Existing producer | Inventory field |
|:--|:--|:--|
| `network` | `make network-asset-check` | `minimalDemoRequiredImages` |
| `database` | `make database-asset-check` | `minimalDemoRequiredImages` |
| `delegation` | [`scripts.minimal_delegation qualify` preview](minimal-delegation.md#disposable-qualification-and-evidence) | `workerProbeImages` |
| `argo` | [`scripts.minimal_argo install` preview](minimal-argo-lifecycle.md#preview-and-execute) | `requiredWorkerImages` |

For network and database, copy the field's role-indexed JSON object verbatim
into the inventory file. This example extracts it from the JSON line in
`$report`, preserving the remaining producer output in its original file.
Use one fresh mode-`0600` inventory file per phase.

```sh
umask 077
python3 -B - "$report" "$inventory" <<'PYTHON'
import json
import sys
from pathlib import Path

reports = [
    json.loads(line)
    for line in Path(sys.argv[1]).read_text().splitlines()
    if line.startswith('{"minimalDemoRequiredImages":')
]
assert len(reports) == 1, "Expected one asset-check inventory"
with Path(sys.argv[2]).open("x") as handle:
    json.dump(reports[0]["minimalDemoRequiredImages"], handle, indent=2)
PYTHON
```

For delegation and Argo, use the exact preview array as the value of
`"worker"` and use `[]` for `"control-plane"`. Review the original output,
the phase, placement and every immutable reference. The staging checkout
verifies the exact role inventories offline. The network and database asset
checks compare their renders against the [staging inventory](../clusters/local-kind/minimal-demo/staging-images.yaml).
The delegation and Argo inventories use the same pinned inputs as their
previews. If the selected checkout produces a different inventory, stop and
review the provider revision and staging catalog together. For each phase,
run this offline preview from the staging checkout with absolute private paths:

```sh
uv run --locked --offline --no-sync python -B -m scripts.minimal_bootstrap stage-images \
  --state-root "$attempt" --phase "$phase" --inventory "$inventory"
```

Review the exact attempted target and its local evidence. Approve the printed
`inventoryDigest` after comparing the references with the selected provider's
producer output. It binds the phase, inventory, attempt path, reviewed
provider artifact, staging executable digest, physical attempt directory,
original owner, Docker engine, node IDs and cluster incarnation. Pass the
approved digest to a separately authorized execution:

```sh
uv run --locked --offline --no-sync python -B -m scripts.minimal_bootstrap stage-images \
  --state-root "$attempt" --phase "$phase" --inventory "$inventory" \
  --inventory-digest "$reviewed_inventory_digest" --execute
```

Execution holds the minimal-demo target lock. It rechecks the verified daemon,
original node containers and their lifetimes, cluster incarnation and approved
tooling cgroups. It records Kubernetes Node UIDs from live observations and
compares them across pulls and earlier staging receipts. A missing reference
is pulled directly into the assigned capped node's CRI store. Each pull can
run for up to 120 seconds plus its termination grace period. Each phase has
a 900-second deadline. Already verified cache entries skip the pull.

The node's writable Docker `/var` volume must resolve to a native ext4
filesystem covered by a positive image allowance in the prepared selection.
This matters when the Docker daemon's image store and its node volumes use
different devices. Staging checks free space before and after pulls against
the 10 GiB floor and the per-filesystem image allowance. The allowance
comparison uses the drop in shared filesystem free space since cold admission.
Unrelated disk activity can affect this observation in either direction,
and a single pull may cross the threshold before the next check.
Use the separate network, database, delegation and Argo commands for the
installed qualification gates.

Require a private `image-staging-<phase>-<id>.json` receipt with
`status: staged` and the observed repository and config digests for every
assigned image. The receipt includes Docker container IDs, live Kubernetes
Node UIDs, the last image filesystem budget observation and each image's
disposition. Live qualification remains pending until the operation is
exercised on an approved disposable target.

For `invalid-inventory`, `inventory-changed` or `unreviewed-image-digest`,
check the frozen producer report, the approved preview and any reported
cache mismatch. A changed input needs a new review. For `identity-mismatch`,
stop and compare the retained attempt, tooling, daemon and node records. For
`unsupported-storage`, verify the node's Docker volume source and the
approved image filesystem. For `resource-floor`, compare available bytes,
the cold baseline and the reviewed allowance, and inspect the tooling scope.

Keep incomplete receipts for `timeout` or `cancelled`. A `pendingPull` records
the image, node and retry horizon even if interruption leaves its cache
outcome unknown. An approved retry repeats the same invocation, verifies the
live target again and writes a new receipt. It can reuse any verified cache
entries. If an earlier pull may still be running, an `earlier-pull-pending`
refusal blocks further pulls until the monotonic deadline on the same host
boot. Use `retryAfter` as a wall-clock estimate. If the prior receipt lacks
the node binding or deadline, preserve it and stop. Never delete or edit
evidence to enable a retry.

For `invalid-runtime-inventory`, inspect the node's CRI image service.
An unreadable listing or an unidentified entry cannot authorize a pull.
A successful listing still requires exact digest readback for each image.

## Diagnose a refusal

- For `reviewed-selection` or `reviewed-provider`, check the private paths,
  requested pin, clean checkout and its digest. Correct the reviewed input
  before retrying.
- For `host-identity`, `tooling-scope` or `docker-daemon`, verify the chosen
  boot, cgroup lifetime and daemon. Keep failed observations for review.
- For `loopback-port`, stop and review the conflict. A different port requires
  a newly reviewed selection.
- For `pinned-tools` or `daemon-prerequisites`, review the versions, native
  engine sizing, cached node image, shared kind network and target absence.
- For `physical-stores` or `physical-admission`, inspect the approved mounts,
  disjoint reservations, cgroup permissions and reported memory and disk
  remaining. Keep the resource allowances and floors intact.
