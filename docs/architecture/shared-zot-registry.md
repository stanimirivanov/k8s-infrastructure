# Shared zot registry deployment and qualification plan

Status: Proposed for review under [Infrastructure #226](https://github.com/stanimirivanov/k8s-infrastructure/issues/226), M06. Service qualification is pending.

## TL;DR

- For the demo, Infrastructure selected two OCI Always Free A1 VMs in separate Frankfurt availability domains. One would serve zot v2.1.23 outside consumer clusters. The other would restore from the private backup bucket after loss of the serving VM and its volume.
- Operations approves access and releases retention holds. Infrastructure enforces them. Consumers enroll their own credentials and verify their own releases.
- Qualify two synthetic tenants through the real TLS endpoint. Repeat the digest, referrer and access tests after collection and isolated restore.
- Limit planned maintenance downtime to 15 minutes per event. The two-hour recovery target remains pending a timed restore. Require a verified independent recovery copy before approving each release. The 24-hour recovery point objective applies only to reproducible, unpublished staging content.

## Deployment to review

Propose a single non-root zot process supervised by systemd on an Infrastructure-managed Linux VM on a separate, always-on host. The demo laptop and disposable target can both go offline while the registry continues serving release CI. Use a persistent filesystem dedicated to registry content, capacity monitoring, and an independently restorable backup in a separate failure domain. Give the service a stable DNS name and a certificate that the publisher, operator laptop and fresh target can validate. Keep the certificate issuer, DNS and registry storage available independently of every consumer cluster. This topology has one serving host. Maintenance or host loss interrupts pulls until restart or restore.

The demo has a $0 cost ceiling. In `root/perfeng-demo`, plan two Linux `VM.Standard.A1.Flex` instances at 1 OCPU and 6 GB RAM each in different availability domains of `eu-frankfurt-1`. Allocate both before the demo so recovery can start on the second VM without waiting for a new allocation. Both machines depend on the Frankfurt region. The recovery exercise covers loss of the primary VM and volume.

Infrastructure verified the private Standard Object Storage bucket `perfeng-demo-zot-backups` in the same compartment and region (`NoPublicAccess`). It is the backup destination for the demo. Independent readback of release content and a restore from this bucket are still pending.

The tenancy reported 2 A1 OCPUs, 12 GB of A1 memory and 200 GB of free-tier block storage available at selection. Before provisioning, recheck free-tier headroom for both boot and data volumes and for the retained backup bytes and requests. Record the actual VM placements and volume sizes once allocated. Free capacity can be unavailable and idle A1 instances can be reclaimed. Check both machines before the demo window. Infrastructure and Operations still need to record the endpoint, client networks, trust distribution and operator coverage. [Oracle Always Free resource limits](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)

For implementation, pin the platform-specific zot binary by reviewed digest and use its native service configuration, repository access controls, retention and logging. Prefer the host’s existing service manager and backup tooling. Offline review should expose the exact endpoint, storage mount identity, non-secret configuration and changes in grants. At service startup, an absent or unexpected data mount must stop startup before an empty registry can accept writes. Qualify changes to the binary or storage layout against a restored copy before rollout. Rollback uses the last compatible binary/configuration and a verified data recovery point. [zot release](https://github.com/project-zot/zot/releases/tag/v2.1.23) · [Configuration](https://zotregistry.dev/v2.1.23/admin-guide/admin-configuration/)

## Frankfurt provisioning plan for review

### Placement and $0 budget

Use the tenancy's Frankfurt home region and `root/perfeng-demo`. Propose AD-1 for the serving VM and AD-2 for recovery. Resolve the tenancy-specific AD names and check A1 availability before applying. Pin the OCID of an Always Free-eligible ARM64 Linux platform image and the digest of the ARM64 zot binary. Keep the recovery VM running and its data disk available for the rehearsal.

| Item | Proposed allocation | $0 check |
| --- | --- | --- |
| Compute | Two `VM.Standard.A1.Flex` instances, 1 OCPU and 6 GB each | A 31-day month uses 1,488 OCPU-hours and 8,928 GB-hours against the shared monthly allowances of 1,500 and 9,000. Include earlier usage in the same billing month. |
| Boot and data | Per VM, one 50 GB boot volume and one 50 GB paravirtualized data volume in that VM's AD, using Oracle-managed keys | 2 × (50 + 50) = 200 GB, the entire regional free allocation. Budget Balanced boot volumes (10 VPUs/GB) and Lower Cost data volumes (0 VPUs/GB), with auto-tuning off. Confirm these settings in the free-tier estimate. An extra disk, including an orphaned boot volume on retry, breaks the budget. |
| Independent backups | Existing Standard bucket `perfeng-demo-zot-backups` | Read-only verification returned zero bytes in this bucket. Budget the retained releases, referrers, base and staging copies, request retries and restore reads against the **tenancy-wide** 20 GB combined storage and 50,000 requests/month. The earlier December usage export recorded four requests for its reporting window. Refresh it for all compartments. Size the retained backup set against the 180-day Perfeng floor before admitting a release. |
| Network and endpoint | One VCN, one internet gateway, two ephemeral IPv4 addresses and an existing DNS zone and certificate issuer | Intra-region transfer and OCI public IPs are free. Budget projected pulls against the unused portion of the tenancy’s 10 TB/month internet egress allowance. Use existing zero-incremental-cost DNS, certificate and CI connectivity. |

The read-only inventory showed 2 OCPUs, 12 GB and 200 GB available. Physical capacity in each AD still needs confirmation. Before apply, Infrastructure records fresh quota, month-to-date usage, expected backup growth and the agreed endpoint costs. If either AD lacks capacity or any item would exceed the free allowance, pause the allocation. Reconcile any partially created resources by identity before retrying. [Always Free allowances](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) · [Network pricing](https://www.oracle.com/cloud/networking/virtual-cloud-network/pricing/) · [Public IP pricing](https://www.oracle.com/cloud/networking/virtual-cloud-network/faq/)

### Network and client access

The read-only inventory returned no VCN in the demo compartment. The provisioner would create a dedicated IPv4 VCN with two regional public subnets, one for each role. Choose a non-overlapping private CIDR after checking the laptop, target and CI routes. Both subnets use the VCN resolver and a shared route table with a default route to the internet gateway. Give each subnet only its own custom stateful security list. Launch each VM with a private address, then assign an ephemeral public IP to its primary VNIC. No load balancer or NAT gateway is needed.

| Path | Rule and acceptance |
| --- | --- |
| Administration | Allow inbound TCP 22 only from the operator's approved public egress CIDR on both VMs. Use SSH keys. Confirm the operator can reach both machines. |
| Registry | Allow TCP 443 to the serving VM from the publisher, installer laptop and fresh target's approved egress CIDRs. Use the same hostname and trusted certificate on all three paths and require zot authentication. During rehearsal, expose the recovery registry only to the isolated verification client. Admit normal traffic after restore checks pass. |
| Recovery | Permit TCP 443 on the recovery subnet from the isolated rehearsal client. Resolve the normal registry hostname to the recovery address for this client during the exercise. For an actual cutover, the network owner admits the approved production client CIDRs and the DNS owner updates the existing record after fencing the primary. Include DNS cache expiry in the recovery time. |
| Host egress | Allow outbound HTTPS for the pinned artifacts, OS repositories and Frankfurt Object Storage, and allow DNS and time synchronization to the selected resolver and time source. Mirror the ingress restrictions in the host firewall. Verify bucket access over TLS with each machine's own identity. |

Before apply, Operations records the hostname, DNS owner and TTL, certificate issuance and recovery path, and the actual source CIDRs outside Git. Confirm how the real CI runner obtains stable egress. If its address changes, use an existing approved runner with stable egress or bring the access design back for review. Do not silently open SSH or HTTPS to all sources.

### Minimum OCI permissions for this plan

Use the existing read-only identity for inventory and verification. An IAM administrator grants the temporary provisioning group only the API permissions below, restricted to the demo compartment and Frankfurt for regional writes. Bind each grant to its stated operation and resource type. Use existing platform-image read access where applicable. These are proposed grants for the CLI path and still need validation on the selected image and network.

| Operation | Permissions for the selected request |
| --- | --- |
| Create the VCN and internet gateway | `CreateVcn`: `VCN_CREATE`. `CreateInternetGateway`: `INTERNET_GATEWAY_CREATE`, `VCN_ATTACH`. |
| Create route table, role-specific lists and subnets | `CreateRouteTable`: `ROUTE_TABLE_CREATE`, `VCN_ATTACH`, `INTERNET_GATEWAY_ATTACH`. `CreateSecurityList`: `SECURITY_LIST_CREATE`, `VCN_ATTACH`. `CreateSubnet`: `SUBNET_CREATE`, `VCN_ATTACH`, `ROUTE_TABLE_ATTACH`, `SECURITY_LIST_ATTACH`, `DHCP_ATTACH`. |
| Launch two platform-image VMs | `LaunchInstance`: `INSTANCE_CREATE`, `INSTANCE_IMAGE_READ`, `VNIC_CREATE`, `VNIC_ATTACH`, `SUBNET_ATTACH`. The two subnets supply the security lists. `CreatePublicIp` for an ephemeral address requires `PRIVATE_IP_ASSIGN_PUBLIC_IP`. |
| Create and attach the data volumes | `CreateVolume`: `VOLUME_CREATE`. `AttachVolume`: `VOLUME_ATTACHMENT_CREATE`, `VOLUME_WRITE`, `INSTANCE_ATTACH_VOLUME`. Match each volume's AD to its VM before attachment. |

The IAM administrator owns policy and dynamic-group changes. After launch, bind each instance principal by its exact instance identity. Limit grants to `perfeng-demo-zot-backups`. Propose `OBJECT_CREATE` for the backup writer to put new, uniquely named objects and `OBJECT_READ` for the recovery principal to verify and restore objects named in the independent inventory. Use bounded chunks and single-part PUTs. Multipart upload would require overwrite authority and needs a separate review. Keep retirement and deletion with Operations. Registry publishers and clients receive zot grants only. Remove temporary create/attach permissions once verified. A later real cutover needs separate authority for the recovery security-list update and DNS record edit. [Core API permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/corepolicyreference.htm) · [Object Storage API permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/objectstoragepolicyreference.htm)

### Review and execution boundary

After approval, provision the network first and verify effective ingress and egress. Create and identify each VM and disk before proceeding to the next pair. Check that registry data, metadata and staging workspace fit within the usable 50 GB data filesystem on each machine. Mount the data disk by verified filesystem identity and keep zot stopped if the mount is missing. Recheck actual shape, AD, attachments, free allowances and billing after allocation. If one host cannot be allocated, preserve and report the partial inventory for an operator decision. Qualify connectivity from the three real clients and independent backup readback before the timed restore in step 5. The two-hour target remains pending that measurement.

## Availability, recovery and release approval

| Objective | Limit and measurement |
| --- | --- |
| Planned maintenance | Schedule outside the demo and active installations. Allow at most **15 minutes per event**, from the first unavailable pull until an authenticated client fetches and verifies a retained artifact at the normal endpoint. |
| VM and volume loss | **Two-hour recovery time objective (RTO)** from service unavailability. Include detection, recovery VM preparation, restore, DNS/TLS and access checks. Any time spent replacing an unavailable recovery VM also counts. Stop the clock when a fresh client at the normal registry name verifies the current and designated rollback releases and the restored service enforces current access restrictions. |
| Approved releases | **Zero data loss (RPO = 0)** from the instant of approval until authorized retirement. Recover the exact approved bytes by their original digests, including shared content and required referrers. |
| Reproducible, unpublished staging | **24-hour maximum RPO.** Keep a completed, restorable staging recovery point at most 24 hours behind the time of failure. Allow for backup duration and failed runs when scheduling and monitoring copies. |

Before Operations approves a release or Deploy marks it available, the publisher supplies the
candidate descriptor digest and its complete member inventory. Infrastructure copies the set
to storage independent of the serving VM and volume. Verification reads from that destination
with access to the primary store disabled. For Perfeng the set includes the descriptor,
workload and enrollment manifests and layers, installer inputs and handoff, SBOM, and signed
provenance with its verification bundle and referrer relationship. Incremental copies may
reuse content after verifying its digest and continued protection at the destination.

For a full backup, quiesce writes and garbage collection while taking a consistent snapshot
of registry content, metadata and access configuration. Keep private recovery inputs under
separate custody. Pair the base backup with verified incremental copies for later approvals.

Infrastructure records the candidate digest, recovery point identifier and successful readback
outside the serving host. Operations checks that evidence against the exact candidate before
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
| 5. Immediate host loss and restore | Immediately after A2 approval, simulate loss of the disposable VM and its volume. On the recovery A1 VM in the other availability domain, restore from `perfeng-demo-zot-backups` with access to the primary VM and volume blocked. Restore service configuration, trust and privately held dependencies. Reconcile current grants and revocations before admitting clients. | Using the normal registry hostname in the isolated test network, a fresh client verifies A1, A2 and all required referrers at their original digests. Repeat tenant denials and protected-tag tests. Record elapsed time from outage to completed client and access checks (at most two hours), and the age at failure of the last verified staging recovery point (at most 24 hours). |
| 6. Collection and retirement | Remove convenience tags, leave an unprotected disposable control, then run a complete collection cycle. Retire A1 only after separate approval and collect again. | The control is gone. Before retirement both protected sets and referrers verify by digest. After retirement A2 still verifies, including the shared member. |
| 7. Planned maintenance | During an approved test window exercise a service restart or upgrade, probing from an authenticated client throughout. | Record the first failed pull and the first verified post-maintenance pull, or uninterrupted success. Downtime per event is at most 15 minutes. |

Infrastructure hands consumers the service revision, configuration identity, endpoint/trust information, scoped grant evidence, tested media types, and sanitized collection and restore results. Record failed trials with the stage and recovery action. A missing referrer, unauditable fetch or failed restore keeps #226 open.

## Consumer handoff

The [substrate capability contract](substrate-capability.md) defines the provider boundary. [Perfeng Deploy #12](https://github.com/stanimirivanov/perfeng-deploy/issues/12) verifies a complete signed release, its handoff and a rollback release using this service. Perfeng’s 180-day retention floor and 24-hour offline verification policy belong to that consumer. [Perfeng Deploy #13](https://github.com/stanimirivanov/perfeng-deploy/issues/13) verifies its enrolled Argo identity, exact desired manifests and separately approved preparation. Neither consumer needs another product to onboard for the two-tenant qualification.
