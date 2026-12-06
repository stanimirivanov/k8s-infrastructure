# Shared zot registry deployment and qualification plan

Status: Local implementation in review under [Infrastructure #226](https://github.com/stanimirivanov/k8s-infrastructure/issues/226), M06. Service qualification is pending.

## TL;DR

- During scheduled demo windows, Infrastructure deploys zot v2.1.23 with Helm in a dedicated kind cluster on the operator’s laptop, outside the disposable consumer cluster. The laptop may be offline between windows.
- Operations approves access and releases retention holds. Infrastructure enforces them. Consumers enroll their own credentials and verify their own releases.
- Qualify two synthetic tenants through the real TLS endpoint. Repeat the digest, referrer and access tests after collection and isolated restore.
- Limit planned maintenance downtime to 15 minutes per event. The two-hour recovery target remains pending a timed restore. Require a verified independent recovery copy before approving each release. The 24-hour recovery point objective applies only to reproducible, unpublished staging content.

## Laptop deployment and demo windows

Infrastructure installs one non-root zot replica with Helm in a dedicated local kind cluster on the demo laptop. Use a separate cluster name and kubeconfig from the disposable consumer cluster. Bind the registry data directory to a dedicated persistent volume via a PVC. Verify the mount identity before accepting writes. A registry Pod replacement must preserve its contents, and rebuilding the consumer cluster must leave the registry reachable. [zot Kubernetes and Helm guide](https://zotregistry.dev/v2.1.23/install-guides/install-guide-k8s/)

Retain the kind cluster configuration, pinned kind node image, reviewed Helm chart version and checksum, zot v2.1.23 image digest and non-secret Helm values independently of the registry. A fresh cluster must be able to obtain all bootstrap artifacts while the original registry is down. Check the rendered workload for the selected image, PVC mount, TLS and access configuration. Size the laptop for both clusters and a fresh restore volume. Qualify changes on a restored copy and retain the last compatible chart, image, values and recovery point for rollback.

Operations schedules a window covering publication, installation, verification and any rollback or restore rehearsal. Keep the laptop awake and connected throughout. Open the window after checking the registry from the protected publisher, installer and fresh target at the normal TLS hostname. At close, quiesce writes and garbage collection, finish the final backup and verify its recovery point in the local S3 bucket before powering down. Schedule jobs that need the registry inside a window.

### Access and recovery inputs

Before the first window, Infrastructure and Operations agree on a publisher route reachable during the demo, the registry hostname, DNS owner and certificate recovery procedure. An isolated runner on an approved local network is one candidate for the protected release job. The current GitHub-hosted handoff workflow has no verified route to the local registry endpoint. Restrict registry HTTPS to the agreed clients and administration to the operator. Test DNS, hostname and CA validation from each client, including the fresh target before workloads exist.

Keep the cluster rebuild inputs, approved digest inventory, current grants and revocations, and access to DNS, certificate recovery and the backup reader available independently of the registry cluster and its volume. Keep credentials under private operator custody. Recovery from loss of the physical laptop remains **unverified**. The rehearsal below assumes the laptop and container runtime survive.

### Independent backup and $0 ceiling

Run from the Infrastructure checkout on a Linux amd64 laptop with Docker Engine, Bash, curl with SigV4, OpenSSL, Python with bcrypt, jq, flock, gzip, tar and sha256sum. The first run downloads checksum-pinned tools and the Helm chart. It needs network access to their public sources and container registries. Preview the resource names with `addons/zot-demo/demo.sh plan`.

```sh
addons/zot-demo/demo.sh prepare --execute
```

This command provisions both services, publishes synthetic current and rollback releases, takes a quiescent snapshot, and reads it back through a separate bucket reader. Repeating it on the same laptop checks the existing release digests and creates a new recovery point. The registry serves HTTPS on loopback port 15443. The pinned SeaweedFS S3 provider serves HTTPS on loopback port 18334 in a separate Docker container and named volume. The operator needs no cloud account or manually provisioned bucket credentials.

The private bucket is `perfeng-demo-zot-backups`. Setup, backup writer and read-only verifier have separate generated identities. The writer uses conditional creation at a key derived from the archive SHA-256. The verifier downloads the archive, checks the SHA-256 against the recovery point, then walks the rollback and current OCI graphs and their referrers against the independent publication inventory. The archive contains the quiesced registry volume, public CA, chart, values, kind configuration and release inventory. Current private credentials and trust keys remain under operator custody on the laptop.

The operator can repeat readback with `addons/zot-demo/demo.sh verify --execute`. Inspect the value-free release digests and latest recovery point in `${XDG_STATE_HOME:-$HOME/.local/state}/perfeng/zot-226/evidence/`. Preserve that directory and the adjacent private state. If ownership checks fail, inspect the dedicated kind cluster UID, Docker resource labels and state directory before retrying. An interrupted quiescent snapshot can leave zot scaled down. Run `addons/zot-demo/demo.sh deploy --execute` to reconcile it and verify access before taking another backup.

The local disk is shared by the serving and backup failure domains. Before admitting real releases, measure free space against full snapshots, approval cadence, restore workspace and retention holds over the 180-day floor. Physical laptop loss requires an additional independently operated destination. External runner and consumer access still need an approved route and trust configuration.

The separately authorized `addons/zot-demo/demo.sh restore --execute` rehearsal stops the original kind node, brings up a new cluster with a fresh volume, restores from the local bucket and checks the published digests and access at the original endpoint. Reserve the maintenance window and verify available capacity first. If interrupted after fencing, preserve both clusters and inspect their identities and endpoint ownership before recovery. Record the observed elapsed time before claiming the two-hour target.

## Availability, recovery and release approval

| Objective | Limit and measurement |
| --- | --- |
| Planned maintenance | Schedule around active installations. During a scheduled service window allow at most **15 minutes per event**, from the first unavailable pull until an authenticated client fetches and verifies a retained artifact at the normal endpoint. |
| Registry cluster and volume loss | **Two-hour recovery time objective (RTO)** during a demo window, pending a timed restore on the same laptop. Start at the first unavailable pull when the registry cluster and its persistent volume are lost. Include detection, kind cluster creation, fresh volume binding, Helm installation, bucket restore, DNS/TLS and access checks. Stop when a fresh client verifies the current and rollback releases and their referrers at the normal endpoint and the restored service enforces current restrictions. |
| Approved releases | **Zero data loss (RPO = 0)** from the instant of approval until authorized retirement. Recover the exact approved bytes by their original digests, including shared content and required referrers. |
| Reproducible, unpublished staging | **24-hour maximum RPO.** During each service window, keep a completed, restorable staging recovery point at most 24 hours behind the time of failure. Refresh and verify an aged recovery point before reopening after a shutdown. Allow for backup duration and failed runs when scheduling and monitoring copies. |

Before Operations approves a release or Deploy marks it available, the publisher supplies the
candidate descriptor digest and its complete member inventory. Infrastructure copies the set
to storage independent of the registry cluster and volume. Verification reads from that destination
with access to the primary store disabled. For Perfeng the set includes the descriptor,
workload and enrollment manifests and layers, installer inputs and handoff, SBOM, and signed
provenance with its verification bundle and referrer relationship. Incremental copies may
reuse content after verifying its digest and continued protection at the destination.

For a full backup, quiesce writes and garbage collection while taking a consistent snapshot
of registry content, metadata and access configuration. Keep private recovery inputs under
separate custody. Pair the base backup with verified incremental copies for later approvals.

Infrastructure records the candidate digest, recovery point identifier and successful readback
outside the serving cluster and its volume. Operations checks that evidence against the exact candidate before
approval. A partial copy, missing referrer, digest mismatch or missing confirmation leaves the
candidate staged. Retrying verifies the same candidate and copy. A changed candidate needs its
own evidence. Keep the copy and the independent record of approved releases through the
applicable retention holds.

## Tenant onboarding and retention

Operations approves a private repository prefix, the identities permitted to use it, and an owner for retirement. Infrastructure registers explicit per-repository grants. For the first qualification, use distinct service accounts over TLS with privately provisioned credentials. Restrict access to the authentication store and its backups. Record the endpoint, CA identity, principal, repository, granted actions and grant revision as value-free evidence. Deliver credential material through the authorized private channel. The consumer’s authorized operator binds the credential on its own target. [Access control](https://zotregistry.dev/v2.1.23/articles/authn-authz/)

| Principal | Proposed grant within one tenant |
| --- | --- |
| Publisher | Read and create content and new release tags in the two designated repositories. Repeating publication checks an existing tag’s digest. A different digest stops publication. |
| Repo-server | Read only the Argo repository. |
| Installer | Read the Argo and release repositories. |
| Retirement operator | Remove a specific approved hold after checking the tenant’s remaining references. Keep this authority separate from publishing. |

Protect each approved set with release-specific tags on every required manifest in its own repository, including the referring attestation. When two releases share a manifest, retain a distinct tag for each hold. Configure zot retention to keep protected tags and allow collection of unprotected test artifacts. Test the create/update/delete permissions as the ordinary publisher. Treat a replaceable or removable protected tag as a qualification failure. During retirement, preview the exact tags and digests, obtain owner approval, then remove only the approved tags. A partial retirement resumes by verifying the surviving holds. Ambiguous ownership stops cleanup. [Retention and garbage collection](https://zotregistry.dev/v2.1.23/articles/retention/)

## Qualification sequence and passing evidence

Run offline configuration and policy checks first, including `make verify` and `make validate`. Live qualification needs an approved disposable registry, two synthetic tenants, disposable consumer target, independent backup destination and a bounded maintenance window. Use positive controls for each principal. A connection error or expired login cannot establish an authorization denial. Use independent UTC observations for each outage and recovery point.

| Step | Exercise | Passing evidence |
| --- | --- | --- |
| 1. Independent bootstrap | Reach the same endpoint from the publisher, installer laptop and a fresh target before workloads exist. Publish synthetic data, reset the disposable consumer target and pull again. | All three paths validate DNS, hostname and CA. The original manifest and layer digests resolve after target reset. |
| 2. OCI and audit | Publish a custom config and artifact type, one gzip content layer, and an attestation referring to the manifest. Use native OCI 1.1 referrer discovery and pull by digest. | Bytes match independently recorded digests. The referrers response names the correct subject’s artifact. Registry observations correlate authenticated principal, repository, requested digest, result and UTC interval without exposing authorization headers. |
| 3. Tenant isolation | Give tenants A and B equivalent private repositories. Exercise each principal’s allowed route first. Attempt cross-tenant read, push, overwrite and delete in both directions. Within A, exercise the narrower repo-server and installer grants and the publisher’s protected-tag restrictions. | Each denial has an attributable authorization result. An authorized reader rechecks original tag targets and bytes. Neither read identity can publish. Repo-server cannot pull release content. |
| 4. Approval gate | Publish synthetic A1 and A2 with a shared workload manifest. Retain A1 as rollback. Interrupt A2’s independent copy before its provenance is present, then retry from the same candidate. | Approval and availability are withheld for the incomplete copy. Destination-only verification of the full A2 set produces evidence for its exact digest before approval. Both sets have protected tags and independent recovery records. |
| 5. Loss of the registry cluster and volume | Immediately after A2 approval, simulate loss of the dedicated registry cluster and its underlying data volume. Record the first failed pull in UTC. Fence the original cluster and underlying storage, including any host-mounted data directory. On the same laptop, create a fresh kind cluster and verify its PVC binds to new, empty storage. Install the pinned Helm release with client access closed and restore the base and approved increments from `perfeng-demo-zot-backups`. Use the independent inventory and privately held recovery inputs. Restore TLS and reconcile current grants before admitting clients. | With the original cluster, backing volume and local snapshots inaccessible, a fresh client uses the normal TLS hostname to fetch A1 (rollback), A2 (current) and their required referrers at the recorded digests. Repeat tenant-denial and protected-tag tests. Record UTC completion, total elapsed time (at most two hours) and staging recovery-point age at failure (at most 24 hours). This measures registry cluster and volume loss on a surviving laptop. |
| 6. Collection and retirement | Remove convenience tags, leave an unprotected disposable control, then run a complete collection cycle. Retire A1 only after separate approval and collect again. | The control is gone. Before retirement both protected sets and referrers verify by digest. After retirement A2 still verifies, including the shared member. |
| 7. Planned maintenance | During an approved test window exercise a service restart or upgrade, probing from an authenticated client throughout. | Record the first failed pull and the first verified post-maintenance pull, or uninterrupted success. Downtime per event is at most 15 minutes. |

Infrastructure hands consumers the service revision, configuration identity, endpoint/trust information, scoped grant evidence, tested media types, and sanitized collection and restore results. Record failed trials with the stage and recovery action. A missing referrer, unauditable fetch or failed restore keeps #226 open.

## Consumer handoff

The [substrate capability contract](substrate-capability.md) defines the provider boundary. [Perfeng Deploy #12](https://github.com/stanimirivanov/perfeng-deploy/issues/12) verifies a complete signed release, its handoff and a rollback release using this service. Perfeng’s 180-day retention floor and 24-hour offline verification policy belong to that consumer. [Perfeng Deploy #13](https://github.com/stanimirivanov/perfeng-deploy/issues/13) verifies its enrolled Argo identity, exact desired manifests and separately approved preparation. Neither consumer needs another product to onboard for the two-tenant qualification.
