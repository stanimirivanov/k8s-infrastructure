# Shared zot registry deployment and qualification plan

Status: Proposed for review under [Infrastructure #226](https://github.com/stanimirivanov/k8s-infrastructure/issues/226), M06. Service qualification is pending.

## TL;DR

- Infrastructure would run zot v2.1.23 on a dedicated Linux host outside consumer clusters. Rebuilding a cluster must leave the registry and its data reachable.
- Operations approves access and releases retention holds. Infrastructure enforces them. Consumers enroll their own credentials and verify their own releases.
- Qualify two synthetic tenants through the real TLS endpoint. Repeat the digest, referrer and access tests after collection and isolated restore.
- Review placement, connectivity, availability and recovery objectives before committing resources. Perfeng can qualify its release after Infrastructure supplies the evidence.

## Deployment to review

Propose a single non-root zot process supervised by systemd on an Infrastructure-managed Linux VM. Use a persistent filesystem dedicated to registry content, capacity monitoring, and an independently restorable backup in a separate failure domain. Give the service a stable DNS name and a certificate that the publisher, operator laptop and fresh target can validate. Keep the certificate issuer, DNS and registry storage available independently of every consumer cluster. This topology has one serving host. Maintenance or host loss interrupts pulls until restart or restore.

Infrastructure and Operations should record the chosen host/site, endpoint, permitted client networks (including release CI), trust distribution, volume capacity and cost ceiling. Agree on acceptable downtime, recovery time and maximum data loss, and size the backup interval accordingly. If one host cannot meet those objectives, revisit placement before implementation. The plan selects no account or billable resources.

For implementation, pin the platform-specific zot binary by reviewed digest and use its native service configuration, repository access controls, retention and logging. Prefer the host’s existing service manager and backup tooling. Offline review should expose the exact endpoint, storage mount identity, non-secret configuration and changes in grants. At service startup, an absent or unexpected data mount must stop startup before an empty registry can accept writes. Qualify changes to the binary or storage layout against a restored copy before rollout. Rollback uses the last compatible binary/configuration and a verified data recovery point. [zot release](https://github.com/project-zot/zot/releases/tag/v2.1.23) · [Configuration](https://zotregistry.dev/v2.1.23/admin-guide/admin-configuration/)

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

Run offline configuration and policy checks first, including `make verify` and `make validate`. Live qualification needs an approved disposable registry, two synthetic tenants, disposable consumer target, independent backup destination and a bounded maintenance window. Use positive controls for each principal. A connection error or expired login cannot establish an authorization denial.

| Step | Exercise | Passing evidence |
| --- | --- | --- |
| 1. Independent bootstrap | Reach the same endpoint from the publisher, installer laptop and a fresh target before workloads exist. Publish synthetic data, reset the disposable consumer target and pull again. | All three paths validate DNS, hostname and CA. The original manifest and layer digests resolve after target reset. |
| 2. OCI and audit | Publish a custom config and artifact type, one gzip content layer, and an attestation referring to the manifest. Use native OCI 1.1 referrer discovery and pull by digest. | Bytes match independently recorded digests. The referrers response names the correct subject’s artifact. Registry observations correlate authenticated principal, repository, requested digest, result and UTC interval without exposing authorization headers. |
| 3. Tenant isolation | Give tenants A and B equivalent private repositories. Exercise each principal’s allowed route first. Attempt cross-tenant read, push, overwrite and delete in both directions. Within A, exercise the narrower repo-server and installer grants and the publisher’s protected-tag restrictions. | Each denial has an attributable authorization result. An authorized reader rechecks original tag targets and bytes. Neither read identity can publish. Repo-server cannot pull release content. |
| 4. Retention and collection | Publish sets A1 and A2 with a shared workload manifest and independent enrollment and release objects. Protect all required members and referrers. Remove convenience tags, leave an unprotected disposable control, then run a complete collection cycle. | The control is gone. Both sets and referrers are still discoverable and byte-verifiable by the original digests. After separately approved retirement of A1, collect again and verify all of A2, including its shared member. |
| 5. Backup and restore | Before retiring A1, quiesce writes and GC and snapshot a consistent registry store, metadata, service configuration and access policy. Back up required private dependencies under separate custody. Restore this point on an isolated host, with an isolated TLS endpoint and no route back to the original store. | Independent clients retrieve both original sets and referrers, repeat tenant denials and protected-tag tests, and measure recovery against approved objectives. Reconcile current grants and revocations before any restored service is eligible for production access. |

Infrastructure hands consumers the service revision, configuration identity, endpoint/trust information, scoped grant evidence, tested media types, and sanitized collection and restore results. Record failed trials with the stage and recovery action. A missing referrer, unauditable fetch or failed restore keeps #226 open.

## Consumer handoff

The [substrate capability contract](substrate-capability.md) defines the provider boundary. [Perfeng Deploy #12](https://github.com/stanimirivanov/perfeng-deploy/issues/12) verifies a complete signed release, its handoff and a rollback release using this service. Perfeng’s 180-day retention floor and 24-hour offline verification policy belong to that consumer. [Perfeng Deploy #13](https://github.com/stanimirivanov/perfeng-deploy/issues/13) verifies its enrolled Argo identity, exact desired manifests and separately approved preparation. Neither consumer needs another product to onboard for the two-tenant qualification.
