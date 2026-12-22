# Kubernetes candidate review, 2026-12-22

## TL;DR

- **Hold both candidates.** Keep the original launcher and locks. Neither is
  approved for installation. Infrastructure proposes 1.36 for further review.
- Scope is one fresh Linux AMD64 `isolated-network-local` sandbox with
  networking and database controllers. No running target was inspected.

## Fresh profile comparison

| Kubernetes | kind | Published node | kubectl |
| --- | --- | --- | --- |
| 1.35.8 | v0.33.0 | `kindest/node:v1.35.8@sha256:07b2536e30b803ed61d1677a79df6115f798ce64c80f9e22f6ed45afd09323c0` | v1.36.8 |
| 1.36.4 | v0.33.0 | `kindest/node:v1.36.4@sha256:099e049362a1526b2db71494e1947aae99bd16290d7c895f2b7ea312e3cbfaed` | v1.36.8 |

[Kind v0.33.0](https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0)
publishes these pairs. Neither reaches the [current patches](../kubernetes-maintenance.md#review-calendar)
1.35.12 and 1.36.8. No image was pulled or built. The bridge buys no
extension beyond 2027-02-28. The successor reaches 2027-06-28. The same
kind release offers 1.37.0 outside the current kubectl 1.35 window and
the controller support intersection below. It lists no 1.38 image.

Linux AMD64 tools were staged separately and SHA-256 checked before local
version queries. Keep them outside the checkout and normal PATH.

| Tool | SHA-256 | Observed |
| --- | --- | --- |
| [kind](https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64) | `aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d` | `kind version` reported v0.33.0, Go 1.26.7 |
| [kubectl](https://dl.k8s.io/release/v1.36.8/bin/linux/amd64/kubectl) | [`ce77dd448bc306a1dee7b5913fa805b2dd1d6039340b8032b17be1b1c0c79f4d`](https://dl.k8s.io/release/v1.36.8/bin/linux/amd64/kubectl.sha256) | `kubectl version --client -o json` reported v1.36.8, Kustomize v5.8.1 |

Both clients are within [one minor](https://kubernetes.io/releases/version-skew-policy/#kubectl)
of both servers. Keep the approved v1.35.0 / v5.7.1 renderer. Changing
embedded Kustomize requires its own output comparison.

## What passed offline

At base `11ed022`, the [pilot](../quality-requirements.md) selected 1.35.0
and kind v0.31.0. For each alternative the harness renders a temporary
two-node configuration with only the node images changed. It preserves
loopback HTTPS, disabled default CNI and absent kube-proxy. The [budget](../node-capacity.md#reviewed-profile-budgets)
remains 4 CPUs / 12 GiB minimum engine, 2 CPUs / 4 GiB cap and
1750m / 3484Mi allocatable per node.

- [Cilium 1.20.3](https://github.com/cilium/cilium/blob/v1.20.3/Documentation/network/kubernetes/compatibility.rst),
  [cert-manager 1.21](https://cert-manager.io/docs/releases/) and
  [CNPG 1.30](https://cloudnative-pg.io/docs/1.30/supported_releases/)
  list 1.35 and 1.36. Stage the [network inputs](../../clusters/local-kind/isolated-network-local/releases.json)
  and [database inputs](../../clusters/local-kind/isolated-network-local/database/releases.json)
  separately. The provider verified 24 network and four database/storage
  selections by digest, with publisher verification only for CNPG.
- With the staged chart and CRDs, the provider rendered 29 CRDs and 29
  network objects for `qual-446`, HTTPS 18443. In an isolated comparison
  only Helm v4.1.4's `--kube-version` argument changed from 1.35.0 to
  each candidate. The parsed lists matched across all three runs. SHA-256
  of Python `json.dumps(documents, sort_keys=True).encode()` for the
  network objects was `2828f9d2b8204b3a48ea9671a094f5cf21bccc1bd29276486fa8445a53371f45`.
  Normal rendering still simulates 1.35.0.
- The [database renderer](../database-and-storage.md#ownership-and-supported-inputs)
  produced 44 cert-manager, 20 CNPG and 14 Barman resources once. These
  static manifests do not negotiate a Kubernetes version. Verify Gateway
  API 1.6.3 discovery, Cilium routing, cert-manager webhook readiness,
  CNPG 1.30.1 and Barman 0.15.1 integration on a real API server.
- Regular container requests for agent and Envoy total 150m / 320Mi
  per node. The worker operator adds 50m / 128Mi and the five database
  controller replicas together request 300m / 448Mi. Even if all five
  land on the worker, this subtotal is 500m / 896Mi. It excludes init
  peaks, system Pods, storage, probes and workloads. Scheduling and host
  headroom remain unproven.

After [bootstrap](../../README.md#development), run `make verify` in a full
clone. The [candidate checks](../../harness/tests/test_kubernetes_candidates.py)
and renderer tests use local fixtures. They do not download releases
or repeat the staged upstream comparison.

[Archive replay](../development/provider-consumer-pin-qualification.md)
checks provider 59b1754 and a separate snapshot of this checkout using the
original consumer reader and seven previews. Both preserve their original
selections. This does not exercise candidate installation or consumer adoption.

## Why installation stops

1. The current loader refuses the proposed profile. Its prerequisite check
   rejects kind v0.33.0 before Docker discovery. Even otherwise ready
   synthetic nodes fail the exact kubelet check. Review the [coupled pins](../kubernetes-maintenance.md#review-together-before-changing-a-pin)
   together, including prestart limits and capacity repair. Do not widen
   the existing allowlist to make a trial pass.
2. The [new storage source](https://github.com/kubernetes-sigs/kind/blob/v0.33.0/pkg/build/nodeimage/const_storage.go)
   (SHA-256 `a50b6d4360d96d90005e8ea76f0d5c5171fd51c1c33ecc7a8049dfa32f3d6803`)
   changes the provisioner to `v20260820-69b56db7` and helper to
   `v20260131-7181c60a`. The helper now tolerates all NoSchedule and
   NoExecute taints instead of only disk pressure under NoSchedule.
   The provider refuses to reuse the [old projection](../../src/k8s_infrastructure_provider/assets/kind-storage.yaml).
   Review scheduling exposure, resolve both image digests and verify the
   matching projection and driver before a separate candidate trial.

## Owner decision required

Infrastructure should recheck the published pairs and patch advisories by
**2026-12-29** and weekly while blocked. Prefer a refreshed 1.36 pair.
If unavailable, evaluate a reproducible build from verified patch sources
or defer new installs and isolate retained use. Record the owner's decision
in [#446](https://github.com/stanimirivanov/k8s-infrastructure/issues/446)
by **2027-01-29**. No exception extends 1.35 support.

Only after the offline blockers clear, require explicit approval for a
named fresh disposable target and verify free capacity. Record exact node
versions, identities, caps and allocatable, API and node readiness, DNS,
PVC write/read, routing and controller health. Repeat after an approved
restart and verify data persistence. Stop on any failure, retain private
evidence and obtain separate cleanup approval. No live checks ran here.

Use the [replacement and rollback procedure](../kubernetes-maintenance.md#replace-a-retained-target)
only after review. Keep the source archive, routing and data recoverable.
A consumer repin and cutover need their own owner decision.
