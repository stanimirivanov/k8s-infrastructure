# Provider target contract for the FleetIQ demo book

## TL;DR

- Use direct `minimal-demo` at `db9f01b7db30a4a72581781af35c04f38f9a1ec7`
  for the book's disposable Infrastructure procedure.
- Match the original host, node and Kubernetes identities across every gate.
  Keep the private provider receipts and review the handoff before FleetIQ staging.
- Keep FleetIQ #156 on `kind-recovery-qualification` at
  `e63865a8b02074ebc979b15e270c7b627e6fa64e`.
- The pinned definitions and offline fixtures establish the provider checks.
  The clean-target run and FleetIQ installation handoff still require live evidence.

## Select the provider profile

The provider decision for the [FleetIQ book][book] retains the direct capped
profile under [Infrastructure #229][decision]. Both profiles use the same
digest-pinned Kubernetes v1.35.0 node image, with one control plane and one
worker. Their contracts differ at creation, qualification and retirement.

| Evidence to review | Book's direct `minimal-demo` | Registered `kind-recovery-qualification` for [FleetIQ #156][recovery-issue] |
|:--|:--|:--|
| Definition and create authority | [Pinned YAML][direct-profile] and [bounded bootstrap][bootstrap]. Select a disposable `qual-` consumer, review the clean revision and executable source digest, and preview the exact selection with `scripts.minimal_bootstrap qualify` without `--execute`. Preview runs offline with no provider access or filesystem changes. Review a fresh physical host admission result and separately approve `qualify --execute` for that selection. Execution rechecks admission before reserving ownership. | [Pinned OpenTofu root][registered-profile] and [registered lifecycle][registered]. Review the disposable declaration, audit policy, `REVIEW.md`, `binding.json` and `plan.txt`. Approve the exact saved-plan path and SHA-256 before `apply`. |
| Host and node bounds | Native Linux amd64, local rootful Docker with systemd cgroups and cgroup v2, and verified ext4 stores. Engine minimum is 4 CPUs and 14 GiB. Reserve 12 GiB for absent nodes and 35 GiB across disk accounts, plus explicit browser and enforced tooling accounts and floors of 4 GiB memory and 10 GiB free disk per accounted filesystem. The tooling scope is capped at 1 CPU and 2 GiB. The adapter creates stopped nodes with 2 CPU/4 GiB and 2 CPU/8 GiB caps, swap disabled and a 2048 PID cap each. It inspects the caps and journals immutable IDs before the first start. The respective scheduling envelopes are 1750m/3484 MiB and 1750m/7580 MiB. | The plan binds the loopback API, worker HTTPS port and reviewed audit-policy mount. The pinned root does not set the direct adapter's first-process caps or run its physical host-admission gate. A valid saved plan and zero-change repeat plan establish registered lifecycle properties. |
| Installed provider gates | Staged Cilium, DNS, policy and verified loopback HTTPS, then bounded database controllers, namespace authority and worker-local Retain storage, then a measured Argo suspend and restore cycle. Each gate binds to the same direct incarnation. | Separate `bootstrap` authorization. The substrate receipt covers neutral network and TLS, CloudNativePG and Retain storage, Argo Workflows and scoped native audit. `bootstrapped.json` covers Argo CD; `verified.json` records Ready nodes and the zero-change repeat plan. FleetIQ separately checks the installed writer fence, protected read, scoped database access and watched Job recovery under [its recovery procedure][registered-consumer]. |
| Teardown | `scripts.minimal_bootstrap down` requires separately approved `--execute` and exact `--confirm-delete`, with the original consumer, context, state root and HTTPS port. The owner nonce, daemon identity, immutable IDs, labels and journals fence removal to owned nodes and their local data. Unknown or extra nodes block removal. Retain the tombstone showing `phase: removed`. | Approve a distinct encrypted destroy plan and digest for the disposable registration. Destroy checks the registration, daemon, state and live `kube-system` UID, then verifies absence and retires the registration. Retain the retirement evidence under Operations custody. |

## Review the direct target handoff

Record one reviewed selection with the exact provider revision, `profileDigest`,
`artifactDigest`, consumer, generated `<consumer>-local` name, Docker context
and verified daemon, exact `kind-<consumer>-local` context, private state root,
dedicated kubeconfig location and selected loopback HTTPS port. Bind the host
boot identity and admission request to that selection. Check that the bootstrap
receipt's `sourceProvenance` identifies the reviewed clean Git revision and
match its `artifactDigest` to the admission request. Match the private owner
record and node journals to their owner nonce, original control-plane and worker
container IDs, and recorded `kube-system` UID used as the cluster incarnation.
Keep the Kubernetes worker node name and UID for consumer checks alongside its
Docker ID. A Kubernetes node UID and a Docker container ID identify different
objects.

| Required receipt | What it establishes for that selection |
|:--|:--|
| [Admission request and current observation][admission] | Reviewed boot, physical stores, artifact digest and exact target. Live bootstrap rechecks admission before reserving ownership. |
| [`<target>.bootstrap.json`, owner and adapter journals][bootstrap] | `coldBootstrapQualified: true`, pre-Cilium allocatable and kernel-lifetime evidence on the original node IDs. The owner phase is `provisioned`. |
| [`<target>.network-qualification.json`][network] | Passing Cilium and DNS, allow and deny traffic, neutral Gateway routing and verified TLS on the original loopback HTTPS mapping. |
| [`<target>.database-qualification.json`][database] | Bounded worker placement, cert-manager issuance, and readiness and replacement checks for CloudNativePG and Barman. |
| [`<target>.delegation-qualification.json`][delegation] | Neutral Job, scoped permissions, retained claim binding, lock exclusion and a replacement Pod reading the checkpoint on the original worker. |
| [Peak JSONL][peaks] and [Argo receipts][argo] | The complete observation window brackets observed controller termination and restoration. Review lifetime peaks, interval counters, host floors, controller UIDs and restored admission against `<target>.argo-lifecycle.json` and `<target>.argo-qualification.<collectionId>.json`. Dormant installation and first `resume` have separate approvals. The measured `suspend` and `resume` each require approval. Use `scripts.minimal_argo cycle` from the coordination checkout to run the original collector, lifecycle and qualifier at the reviewed provider pin. Require the exact `--confirm-target`, a reviewed cycle digest and separate prompted approvals. Keep the cycle journal and require the native qualification receipt to show `phase: qualified` and `reasons: []`. Retain incomplete receipts as refusal evidence. |

Both qualified and incomplete Argo receipts carry `installedAcceptance: false`.
Review `initializerNativePeakCoverage` and sampled initializer overlap
separately. Installed initializer completion and reviewed bounds are required
for the scoped lifecycle gate. A numerical per-initializer peak claim requires
the corresponding native observation.

The direct path emits no registered or generic selectable handoff.
Infrastructure owns the provider readings and review of their consistency.
Operations owns the exact live selection, approvals, host and daemon
observations, namespace/worker readback and private evidence custody. FleetIQ
Deploy owns the reviewed workload and releases namespace identities, owner
labels and template selections with Infrastructure defining the delegation
inputs. FleetIQ Deploy also owns private routes, application credentials and
installed acceptance.

The book's first consumer stage needs the reviewed dedicated access, original
worker identity and verified live namespace identities. Before any separately
approved consumer mutation, privately verify that the dedicated kubeconfig,
including its context, Kubernetes API endpoint and certificate authority,
matches the configuration reported by kind for the exact owned target. Only
then read the live `kube-system` UID through that kubeconfig and match it to the
recorded incarnation. Infrastructure and Deploy review that binding.
[Pinned kubeconfig check][context-check]

Teardown closes the disposable proof and makes the target ineligible for a
subsequent handoff.

Stop at review if a profile, source pin, receipt, approval or live identity is
missing or differs. Record the expected and observed non-secret identities,
last completed phase and refusal. Retain private owner journals and existing
receipts or the disputed plan in Operations custody. Before reservation, retain
the selection and preflight diagnostic if no receipt exists. A mismatch grants
no authority to advance, change profiles, adopt resources or clean up. Keep
kubeconfig contents, state, saved plans and raw audit logs out of the handoff.

## Qualification evidence and limits

The [later cold bootstrap](minimal-bootstrap.md#qualification-boundary)
used a different provider revision and target. Keep its result separate
from both selections above.

- The direct profile's [cold-bootstrap PR][cold-pr] and
  [Argo lifecycle PR][argo-pr] recorded offline fixture evidence and left live
  qualification to separately authorized runs. At the direct pin, the fixtures
  cover host admission refusal, cap inspection and durable journaling before the
  first process, wrong lifecycle/profile and stale source or target refusal,
  capability-gate sequencing, and exact confirmation and owned teardown. In
  particular, `test_generic_lifecycle_refuses_minimal_demo_before_provider_access`,
  `test_cold_bootstrap_receipt_must_bind_exact_source_and_request_before_provider_access`
  and `test_stale_installation_identity_blocks_any_cluster_resource_access`
  exercise the public gate boundaries without a live target.
- At the recovery pin, `test_recovery_qualification_records_uid_before_waiting_for_ready_nodes`
  and `test_recovery_qualification_plan_scopes_audit_and_rejects_policy_tampering`
  exercise saved-plan and audit bindings with fixtures.
  `test_refuses_unsupported_inputs_and_unavailable_pins_before_reservation`,
  `test_refuses_a_replacement_cluster_before_asset_download_or_apply` and
  `test_destroy_refuses_wrong_target_digest_live_uid_and_stale_state_before_apply`
  exercise profile and identity refusal. The [installed #156 record][recovery-results]
  covers registered Job and readback recovery. Preserve its provider
  `substrate-qualification.json` `target` object (`registration`, `clusterName`,
  `kubeSystemUid`) and the exact reviewed audit-policy bytes for that consumer.
- The book's [clean-target proof][clean-target] still needs one separately
  authorized direct run with the evidence in the table, measured controller
  cycle and verified owned retirement. Infrastructure owns repeatable
  [host preparation][host-work], [verified image staging][staging-work] and
  [coordinated peak and lifecycle collection][cycle-work]. FleetIQ Deploy owns
  the remaining [namespace and delegation selections][namespace-work] and
  the consumer preflight. Evidence from different target incarnations cannot
  complete that run.

Before a future switch, Infrastructure and FleetIQ Deploy must review a
separately approved disposable comparison on the proposed exact pin. Require
equivalent fresh physical admission, first-process limits and node scheduling
envelopes, target identity checks and refusal evidence, network/database/
delegation/retention gates, measured Argo suspend and restore with host and
node peak evidence, and separately approved identity-bound teardown. Keep the
direct profile selected until that comparison and the resulting handoff pass
review.

[book]: https://github.com/stanimirivanov/fleetiq-deploy/blob/c87b7903f07be8e65613ac20016a72eaec9225b1/book/minimal-demo/index.html#disposable
[decision]: https://github.com/stanimirivanov/k8s-infrastructure/issues/229
[direct-profile]: https://github.com/stanimirivanov/k8s-infrastructure/blob/db9f01b7db30a4a72581781af35c04f38f9a1ec7/clusters/local-kind/minimal-demo/profile.yaml
[bootstrap]: https://github.com/stanimirivanov/k8s-infrastructure/blob/db9f01b7db30a4a72581781af35c04f38f9a1ec7/docs/minimal-bootstrap.md
[context-check]: https://github.com/stanimirivanov/k8s-infrastructure/blob/db9f01b7db30a4a72581781af35c04f38f9a1ec7/scripts/consumer_runtime.py#L203-L214
[admission]: https://github.com/stanimirivanov/k8s-infrastructure/blob/db9f01b7db30a4a72581781af35c04f38f9a1ec7/docs/host-admission.md
[network]: https://github.com/stanimirivanov/k8s-infrastructure/blob/db9f01b7db30a4a72581781af35c04f38f9a1ec7/docs/minimal-network.md
[database]: https://github.com/stanimirivanov/k8s-infrastructure/blob/db9f01b7db30a4a72581781af35c04f38f9a1ec7/docs/minimal-database.md
[delegation]: https://github.com/stanimirivanov/k8s-infrastructure/blob/db9f01b7db30a4a72581781af35c04f38f9a1ec7/docs/minimal-delegation.md
[peaks]: https://github.com/stanimirivanov/k8s-infrastructure/blob/db9f01b7db30a4a72581781af35c04f38f9a1ec7/docs/minimal-resource-peaks.md
[argo]: https://github.com/stanimirivanov/k8s-infrastructure/blob/db9f01b7db30a4a72581781af35c04f38f9a1ec7/docs/minimal-argo-lifecycle.md
[registered-profile]: https://github.com/stanimirivanov/k8s-infrastructure/blob/e63865a8b02074ebc979b15e270c7b627e6fa64e/clusters/local-kind/kind-recovery-qualification/main.tf
[registered]: https://github.com/stanimirivanov/k8s-infrastructure/blob/e63865a8b02074ebc979b15e270c7b627e6fa64e/docs/registered-kind-targets.md#qualify-a-disposable-recovery-target
[registered-consumer]: https://github.com/stanimirivanov/fleetiq-deploy/blob/c87b7903f07be8e65613ac20016a72eaec9225b1/docs/operations/minimal-demo-recovery-rehearsal.md
[recovery-issue]: https://github.com/stanimirivanov/fleetiq-deploy/issues/156
[recovery-results]: https://github.com/stanimirivanov/fleetiq-deploy/issues/156#issuecomment-7446504896
[cold-pr]: https://github.com/stanimirivanov/k8s-infrastructure/pull/67
[argo-pr]: https://github.com/stanimirivanov/k8s-infrastructure/pull/72
[clean-target]: https://github.com/stanimirivanov/fleetiq-deploy/issues/195
[host-work]: https://github.com/stanimirivanov/k8s-infrastructure/issues/230
[staging-work]: https://github.com/stanimirivanov/k8s-infrastructure/issues/231
[cycle-work]: https://github.com/stanimirivanov/k8s-infrastructure/issues/232
[namespace-work]: https://github.com/stanimirivanov/fleetiq-deploy/issues/194
